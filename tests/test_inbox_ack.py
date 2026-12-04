"""Mail is read once its reader has it (design §4.10 *What survives a restart and a dropped link*, TD-2592, built by
TD-2595): a session's `ao inbox` asks with `hold`, which stamps nothing, prints, flushes, and only then acks the ids it
printed that came back unread; `inbox_ack` alone stamps `read_at`, writes `last_read_at` and clears the bell. A reply
lost on the way, a closed pipe or a killed CLI loses nothing: the next `--unread` shows the same entries again."""

from __future__ import annotations

import io
import json

import pytest
from conftest import park_ticks

from sessionorc import client as clientmod
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, AgentUnavailable, LocalClient
from sessionorc.client import call_sync as _call_sync
from sessionorc.models import MailEntry, Session, now_iso
from shiftlead import cli

SID, OTHER = "ao-w", "ao-v"


@pytest.fixture
async def home(agent):
    """A home agent holding two unattended records, `ao-w` and `ao-v`, the tick parked."""
    await park_ticks(agent)
    for sid in (SID, OTHER):
        s = Session(id=sid, name=sid[3:], kind="interactive", adapter="fake", dir=f"/x/{sid}", host=agent.host)
        s.unattended = True
        agent.sessions[sid] = s
        agent._save(s)
    try:
        yield agent
    finally:
        for sid in (SID, OTHER):
            agent.sessions.pop(sid, None)


def _mail(agent, sid: str = SID, n: int = 1) -> list[str]:
    box = agent.sessions[sid].inbox
    got = []
    for _ in range(n):
        e = MailEntry(id=f"m-{sid[-1]}{len(box):03x}", from_="ao-lead", to=[sid], at=now_iso(), kind="note", text="x")
        box.append(e)
        got.append(e.id)
    agent._save(agent.sessions[sid])
    return got


async def test_a_held_read_stamps_nothing_and_the_next_unread_read_shows_the_same_entries(home):
    """The link dropped with an `inbox` reply in flight: the read was held, no ack came, so the entries, the bell and
    `last_read_at` stand, and the next `--unread` shows them again. The reply's `unread` is the count once acked."""
    agent = home
    ids = _mail(agent, n=2)
    s = agent.sessions[SID]
    s.doorbell_held = {"at": now_iso(), "rings": 3}
    agent._save(s)
    lost = await agent.rpc_inbox(unread=True, hold=True, caller=SID)  # the reply that never reached the CLI
    assert [e["id"] for e in lost["entries"]] == ids and lost["unread"] == 0
    assert all(not e["read_at"] for e in lost["entries"])
    assert s.unread() == 2 and s.doorbell_held and s.last_read_at is None
    again = await agent.rpc_inbox(unread=True, hold=True, caller=SID)
    assert [e["id"] for e in again["entries"]] == ids
    on_disk = agent.store.load(SID)
    assert on_disk.unread() == 2 and on_disk.doorbell_held


async def test_the_count_a_held_read_answers_is_the_one_an_unheld_read_answers(home):
    agent = home
    _mail(agent, n=3)
    agent.sessions[SID].inbox[0].read_at = now_iso()
    for unread in (True, False):
        held = await agent.rpc_inbox(unread=unread, hold=True, caller=SID)
        assert held["unread"] == 0 and len(held["entries"]) == (2 if unread else 3)
    plain = await agent.rpc_inbox(unread=True, caller=SID)  # an older client: stamped at the answer, as before
    assert plain["unread"] == 0 and agent.sessions[SID].unread() == 0 and agent.sessions[SID].last_read_at


async def test_an_ack_stamps_its_own_entries_and_passes_over_the_rest(home):
    """An ack naming another session's id, or one deleted since the read, stamps the rest; an already-read entry keeps
    its own `read_at`; the bell clears and `last_read_at` is the ack's time."""
    agent = home
    mine = _mail(agent, n=3)
    theirs = _mail(agent, OTHER)
    s = agent.sessions[SID]
    s.inbox[0].read_at = earlier = "2026-12-01T10:00:00Z"
    s.doorbell_held = {"at": now_iso(), "rings": 3}
    gone = s.inbox.pop(2).id  # deleted since the read
    got = await agent.rpc_inbox_ack(ids=[*mine, *theirs, gone, "m-nowhere"], caller=SID)
    assert got["acked"] == [mine[1]] and got["unread"] == 0
    assert s.inbox[0].read_at == earlier and s.inbox[1].read_at == s.last_read_at
    assert s.doorbell_held is None
    assert agent.sessions[OTHER].unread() == 1  # not the caller's: untouched
    assert agent.store.load(SID).unread() == 0  # saved


async def test_an_ack_of_only_read_ids_leaves_last_read_at(home):
    agent = home
    ids = _mail(agent, n=2)
    s = agent.sessions[SID]
    for e in s.inbox:
        e.read_at = "2026-12-01T10:00:00Z"
    s.last_read_at = "2026-12-01T10:00:00Z"
    got = await agent.rpc_inbox_ack(ids=ids, caller=SID)
    assert got["acked"] == [] and s.last_read_at == "2026-12-01T10:00:00Z"
    assert (await agent.rpc_inbox_ack(ids=[], caller=SID))["acked"] == []


async def test_the_persons_ack_is_refused_and_the_persons_read_stamps_nothing(home):
    agent = home
    ids = _mail(agent, n=2)
    with pytest.raises(RpcError, match="a session's own"):
        await agent.rpc_inbox_ack(ids=ids, caller=None)
    for hold in (False, True):
        read = await agent.rpc_inbox(id=SID, hold=hold, caller=None)
        assert [e["id"] for e in read["entries"]] == ids and read["unread"] == 2
    assert agent.sessions[SID].unread() == 2 and agent.sessions[SID].last_read_at is None


async def test_the_acks_reply_carries_the_mail_line_after_the_ack(home):
    """Over the socket: the held read's `mail` line still counts the entries; the ack's reply, read last, does not."""
    agent = home
    ids = _mail(agent, n=2)
    async with LocalClient(caller=SID) as me:
        await me.call("inbox", hold=True)
        assert (clientmod.last_mail or {}).get("unread") == 2
        got = await me.call("inbox_ack", ids=ids[:1])
        assert got["unread"] == 1 and clientmod.last_mail["unread"] == 1
        await me.call("inbox_ack", ids=ids)
        assert clientmod.last_mail is None
        with pytest.raises(AgentError, match="a session's own"):
            async with LocalClient() as person:
                await person.call("inbox_ack", ids=ids)


# ── the CLI's half: a fake host agent, so the order of the calls and what each carried is read ──────────────────


class _Fake:
    """`call_sync` answering `inbox` with two entries, one read already; `ignore` names what the reply's `ignored` says,
    `fail` an exception the ack raises."""

    def __init__(self, *, ignore: list[str] | None = None, fail: Exception | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.ignore, self.fail = ignore or [], fail

    def entries(self) -> list[dict]:
        base = {"from": "ao-lead", "from_role": "controller", "kind": "note", "to": [SID], "text": "x"}
        return [
            {**base, "id": "m-1", "at": "2026-12-04T09:00:00Z", "read_at": "2026-12-04T09:01:00Z"},
            {**base, "id": "m-2", "at": "2026-12-04T09:02:00Z", "read_at": None},
        ]

    def __call__(self, method: str, **params):
        self.calls.append((method, params))
        if method == "inbox":
            clientmod.last_ignored = list(self.ignore)
            return {"id": SID, "entries": self.entries(), "threads": {}, "sends": [], "unread": 0}
        if method == "inbox_ack":
            if self.fail:
                raise self.fail
            return {"id": SID, "acked": params["ids"], "unread": 0}
        raise AssertionError(method)

    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]


@pytest.fixture
def as_session(monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_SESSION", SID)
    monkeypatch.setattr(cli, "_own_model", lambda: None)

    def use(fake: _Fake) -> _Fake:
        monkeypatch.setattr(cli, "call_sync", fake)
        return fake

    return use


def test_a_sessions_read_asks_with_hold_then_acks_only_what_it_printed_unread(as_session, capsys):
    fake = as_session(_Fake())
    assert cli.main(["inbox"]) == 0
    assert fake.calls == [("inbox", {"unread": False, "hold": True}), ("inbox_ack", {"ids": ["m-2"]})]
    out = capsys.readouterr().out
    assert "2 shown, 0 unread" in out and "unread" not in out.split("0 unread", 1)[1]  # each shown entry reads *read*
    assert out.count("· read") == 2


def test_json_keeps_its_shape_and_every_shown_entry_carries_its_read_at(as_session, capsys):
    fake = as_session(_Fake())
    assert cli.main(["--json", "inbox"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert set(got) == {"id", "entries", "threads", "sends", "unread"}
    first, second = got["entries"]
    assert first["read_at"] == "2026-12-04T09:01:00Z"  # already read: its own time kept
    assert second["read_at"] and set(second) == set(fake.entries()[1])


def test_a_home_that_ignored_hold_stamped_already_so_no_ack_is_sent(as_session, capsys):
    fake = as_session(_Fake(ignore=["hold"]))
    assert cli.main(["inbox"]) == 0
    assert fake.methods() == ["inbox"]


def test_a_closed_stdout_sends_no_ack(as_session, monkeypatch):
    fake = as_session(_Fake())

    class Closed(io.StringIO):  # the write buffers; the flush before the ack finds the pipe closed
        def flush(self):
            raise BrokenPipeError

    monkeypatch.setattr("sys.stdout", Closed())
    with pytest.raises(BrokenPipeError):
        cli.main(["inbox"])
    assert fake.methods() == ["inbox"]


@pytest.mark.parametrize("fail", [AgentError("boom"), AgentUnavailable("host agent closed the connection")])
def test_a_failed_ack_exits_0_with_one_stderr_line(as_session, capsys, fail):
    as_session(_Fake(fail=fail))
    assert cli.main(["inbox"]) == 0
    err = capsys.readouterr().err
    assert [line for line in err.splitlines() if line.startswith(cli.ACK_FAILED)] and err.count("show again") == 1


def test_a_persons_read_asks_without_hold_and_acks_nothing(monkeypatch, capsys):
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    calls = []

    def fake(method, **params):
        calls.append((method, params))
        return {"id": "person", "entries": [], "threads": {}, "sends": [], "unread": 0}

    monkeypatch.setattr(cli, "call_sync", fake)
    assert cli.main(["inbox"]) == 0
    assert calls == [("inbox", {"unread": False})]


def test_msg_pick_reads_with_hold_and_never_acks(as_session):
    fake = as_session(_Fake())
    assert cli._offered("m-2") == []
    assert fake.calls == [("inbox", {"hold": True})]


# ── end to end, against a real host agent ───────────────────────────────────────────────────────────────────────


def test_a_read_whose_reply_was_lost_shows_again_and_ao_inbox_ends_with_no_unread_line(
    subprocess_agent, tmp_path, monkeypatch, capsys
):
    sid = _call_sync("create", name="reader", dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])["id"]
    try:
        _call_sync("msg", to=sid, text="from the person")
        monkeypatch.setenv("SHIFTLEAD_SESSION", sid)
        monkeypatch.setattr(cli, "_own_model", lambda: None)
        lost = cli.call_sync("inbox", unread=True, hold=True)  # answered, never printed: no ack
        assert len(lost["entries"]) == 1
        assert cli.main(["inbox", "--unread"]) == 0
        out = capsys.readouterr().out
        assert "1 shown, 0 unread" in out and "from the person" in out and "· read" in out
        assert "unread messages" not in out  # the ack landed: no unread line
        assert cli.main(["inbox", "--unread"]) == 0
        assert "0 shown, 0 unread" in capsys.readouterr().out
        monkeypatch.delenv("SHIFTLEAD_SESSION")
        assert _call_sync("get", id=sid)["unread"] == 0
    finally:
        _call_sync("kill", id=sid)
