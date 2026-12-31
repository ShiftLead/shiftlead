"""Branches of the mail code that no other test ran, written before the functions that hold them were cut
(design §6 *No function in this repo's code is over a complexity of ten*, *How a slice lands*; TD-3712)."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks
from test_director_work import _director, _send, _work, live  # noqa: F401 — `live` is a fixture
from test_notify import _on, _pass, _session, _z, sent  # noqa: F401 — `sent` is a fixture

from sessionorc import mail, unanswered
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import PERSON, MailEntry, Session, Tally, now_iso

pytestmark = pytest.mark.integration

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc"], "unattended": True}


async def _mk(person, tmp_path, name: str, **kw) -> str:
    d = tmp_path / name
    d.mkdir()
    return (await person.call("create", name=name, dir=str(d), **SHELL, **kw))["id"]


def _rec(**kw) -> Session:
    r = Session(id="ao-x-tl", name="tl", kind="interactive", adapter="claude-code", dir="/tmp/x", profile="max")
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_a_gated_stamp_with_no_reset_time_carries_none():
    stamp = unanswered.read(_rec(state="idle"), "ao-x-tl", question_at=now_iso(), at=now_iso(), over={})
    assert stamp["state"] == "gated" and "resets" not in stamp and stamp["gate"] == {"profile": "max"}


@pytest.mark.parametrize(
    "stamp",
    [
        {"state": "held", "stopped_by": "unserved", "name": "tl", "since": now_iso(), "repo": "x"},
        {"state": "working", "name": "tl", "waiting": "many"},
    ],
)
def test_a_stamp_that_cannot_be_worded_says_the_plain_line(stamp):
    assert unanswered.words(stamp) == "tl did not answer."


def test_an_archive_of_another_entry_settles_nothing():
    reading = {"prs": {}, "ledger": {"entries": []}, "completed": []}
    ask = {"at": "2026-01-01T00:00:00Z", "about": "TD-2"}
    other = [{"id": "TD-3", "fields": {"resolved": "2026-06-01"}}]
    assert mail.work_settles(ask, reading, other) is None
    assert mail.work_settles(ask, reading, [*other, {"id": "TD-2", "fields": {"resolved": "2026-06-01"}}]) == (
        "settled",
        None,
    )


def test_permit_answers_an_unattended_records_prompt_alone():
    me = _rec(id="ao-d", name="d", capabilities=["permit"])
    other = _rec(id="ao-w", name="w", kind="agent", unattended=False)
    got = mail.act_gate({"ao-d": me, "ao-w": other}, "ao-d", "decide", {"id": "ao-w"})
    assert got and "`permit` answers an unattended record's prompt alone" in got


def test_no_edge_runs_to_or_from_a_record_that_is_not_there():
    me = _rec(id="ao-w", team="t")
    assert mail.message_edge({"ao-w": me}, "ao-w", "ao-gone") is None
    assert mail.message_edge({"ao-w": me}, "ao-gone", "ao-w") is None


async def test_rows_built_from_records_that_are_gone_or_odd_are_left_out(agent, sent, tmp_path):  # noqa: F811
    _on()
    now = datetime.now(UTC)
    agent._attention = {"ao-gone|state": ("permission", _z(now), "x")}
    agent.person_inbox = [MailEntry(id="m-own", from_=PERSON, to=[PERSON], at=_z(now), kind="ask", text="mine")]
    odd = {"a": "not a spell", "b": {}}
    for key in ("ci_spells", "disk_low", "memory_low", "left_behind"):
        agent._host_rec[key] = dict(odd)
    agent._host_rec["teams"] = {"x-grind": {"work_waiting": {"stopped": {"by": "until"}}}}
    assert agent._notify_rows() == {}


async def test_a_row_whose_beginning_reads_as_no_time_is_not_told(agent, sent, tmp_path):  # noqa: F811
    _on()
    agent._host_rec["disk_low"] = {"a": {"since": "some day"}}
    await _pass(agent, datetime.now(UTC) + timedelta(minutes=2))
    assert sent == [] and "disk_low:a" not in agent.attention_store.notified
    assert _session(agent, tmp_path).id  # the pass went on: the home still takes records
    agent.sessions.clear()


async def test_the_directors_sends_that_are_not_to_the_person_or_are_no_item(agent, tmp_path, live):  # noqa: F811
    await park_ticks(agent)
    async with LocalClient() as person:
        d = await _director(agent, person, tmp_path)
        w = (await person.call("create", **SHELL, name="w", dir=str(tmp_path)))["id"]
        _work(True)
        await agent._director_work_pass(agent.sessions[d])
        with pytest.raises(RpcError, match="--shows is on the director's notes to the person"):
            await agent.rpc_msg(caller=d, to=[w], text="x", shows="fyi")
        with pytest.raises(RpcError, match="a second --about is on the director's sends to the person"):
            await agent.rpc_msg(caller=d, to=[w], text="x", about=["shiftlead#TD-1", "shiftlead#TD-2"])
        checked = await agent._director_checks(d, ["person"], "note", "shiftlead#TD-1", None, None, None, "done")
        assert checked == ("shiftlead#TD-1", {})
        with pytest.raises(RpcError, match="on a note"):
            await _send(agent, d, text="x", shows="bogus", about="shiftlead#TD-1")
        with pytest.raises(RpcError, match="unknown about: nonsense"):
            await _send(agent, d, text="x", shows="fyi", about="nonsense")
        assert agent._lift_send([], "ask", ["person"], [], None, None) is None
        for sid in (d, w):
            await person.call("kill", id=sid)


async def test_an_askers_record_gone_leaves_its_question_waiting_for_nothing(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        rv = await _mk(person, tmp_path, "rv", team="beta", seat={"trigger": "asks"})
        ask = MailEntry(id="m-1", from_="ao-gone", to=[rv], at=now_iso(), kind="ask", text="q", waits="waits on x")
        seat = agent.sessions[rv]
        seat.inbox.append(ask)
        seat.state, seat.limited_reset = "limited", None
        await agent._reroute_waiting(datetime.now(UTC))
        assert ask.open and ask.waits is None
        await person.call("kill", id=rv)


async def test_a_wait_that_reads_the_same_is_not_written_again(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(mail, "PERSON_SENDER_DEPTH", 0)
    async with LocalClient() as person:
        rv = await _mk(person, tmp_path, "rv", team="beta", seat={"trigger": "asks"})
        w = await _mk(person, tmp_path, "w", team="beta")
        async with LocalClient(caller=w) as c:
            await c.call("msg", to=rv, text="which?", kind="ask")
        seat = agent.sessions[rv]
        seat.state, seat.limited_reset = "limited", None
        await agent._reroute_waiting(datetime.now(UTC))
        assert seat.inbox[0].waits.startswith("waits on the person: ")
        marks = []
        monkeypatch.setattr(agent, "_mark", lambda *a, **kw: marks.append(a))
        await agent._reroute_waiting(datetime.now(UTC))
        assert marks == []
        for sid in (rv, w):
            await person.call("kill", id=sid)


async def test_a_question_seat_asked_for_by_no_name(agent):
    with pytest.raises(RpcError, match="--team and --repo each name a team or a repo"):
        await agent._question_seat(team=" ")


async def test_a_note_owes_no_outcome_and_an_unknown_caller_owes_on_none(agent):
    agent.person_inbox.append(MailEntry(id="m-n", from_="ao-gone", to=[PERSON], at=now_iso(), kind="note", text="x"))
    with pytest.raises(RpcError, match="is a note: only a question to the person is answered"):
        agent._owing_question("ao-gone", "m-n")


async def test_the_thread_bound_off_or_at_its_edge(agent, tmp_path, monkeypatch):
    async with LocalClient() as person:
        a, b, c = [await _mk(person, tmp_path, n) for n in ("a", "b", "c")]
        monkeypatch.setattr(mail, "THREAD_BOUND", None)
        agent._check_bounds(a, [b], "m-root", datetime.now(UTC))
        monkeypatch.setattr(mail, "THREAD_BOUND", 1)
        agent.sessions[b].threads["m-root"] = Tally(count=1)
        with pytest.raises(RpcError, match="is at its bound"):
            agent._check_bounds(a, [b], "m-root", datetime.now(UTC))
        assert agent.sessions[b].threads["m-root"].bound_hit
        assert "m-root" not in agent.sessions[c].threads
        for sid in (a, b, c):
            await person.call("kill", id=sid)


async def test_a_pair_at_its_bound_marks_the_side_that_counted(agent, tmp_path, monkeypatch):
    async with LocalClient() as person:
        a, b = await _mk(person, tmp_path, "a"), await _mk(person, tmp_path, "b")
        now = datetime.now(UTC)
        monkeypatch.setattr(mail, "PAIR_BOUND", 1)
        mine, theirs = Tally(count=1), Tally(count=0)
        monkeypatch.setattr(agent, "_pair_peek", lambda r, o, at: mine if r.id == a else theirs)
        with pytest.raises(RpcError, match="have exchanged 1 messages"):
            agent._check_bounds(a, [b], "", now)
        assert mine.bound_hit and not theirs.bound_hit
        for sid in (a, b):
            await person.call("kill", id=sid)


async def test_a_pending_id_is_listed_once_on_every_copy(agent, tmp_path):
    async with LocalClient() as person:
        w = await _mk(person, tmp_path, "w")
        for box in (agent.sessions[w].inbox, agent.person_inbox):
            box.append(MailEntry(id="m-p", from_=w, to=[PERSON], at=now_iso(), kind="ask", text="x"))
        agent._mark("m-p", pending="m-q")
        agent._mark("m-p", pending="m-q")
        assert agent.sessions[w].inbox[-1].pending == ["m-q"] and agent.person_inbox[-1].pending == ["m-q"]
        await person.call("kill", id=w)


async def test_a_pass_that_is_wrong_by_itself_is_refused(agent, tmp_path):
    await park_ticks(agent)
    async with LocalClient() as person:
        lead = await _mk(person, tmp_path, "lead", team="beta")
        w = await _mk(person, tmp_path, "w", team="beta")
        with pytest.raises(RpcError, match="this host agent has no record of it"):
            await agent.rpc_pass_up(id="m-x", recommend="r", caller="ao-nobody")
        async with LocalClient(caller=w) as wc, LocalClient(caller=lead) as lc:
            q = (await wc.call("msg", to=lead, text="rename?", kind="ask"))["entry"]["id"]
            for params, words in (
                ({"answers": 3}, "answers must be a list of lines"),
                ({"answers": [3]}, "at most four lines"),
                ({"answers": ["a", "b", "c", "d"]}, "at most four answers"),
            ):
                with pytest.raises(AgentError, match=words):
                    await lc.call("pass_up", id=q, recommend="r", question="Which name?", **params)
            got = await lc.call("pass_up", id=q, recommend="Keep it", question="Which name?", answers=["Keep it"])
            assert got["answers"] == ["Keep it"], "the recommendation given twice is one answer"
        for sid in (lead, w):
            await person.call("kill", id=sid)
