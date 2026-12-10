"""TD-2679, design §4.9c act 5: the stage pass's close of an ended session carries its condition, `if_ended`. The
record's own host closes it only where it still reads `exited`, unattended, unsuspended and not `moving`, and otherwise
answers `left: true` and changes nothing; the home sends it only to a node at its own build, leaves its copy of a node's
record as it was on a `left` reply, and the word is the home's alone."""

from __future__ import annotations

import pytest
from conftest import park_ticks

from sessionorc import containers
from sessionorc.agent_common import RpcError
from sessionorc.client import LocalClient
from sessionorc.models import Session

CLOSER = {"by": "tick", "why": "no open record names it"}


async def _ended(agent, tmp_path, name: str, **over) -> str:
    d = tmp_path / name
    d.mkdir()
    async with LocalClient() as person:
        rec = await person.call(
            "create", name=name, dir=str(d), adapter="shell", argv=["bash", "--norc"], unattended=True
        )
    s = agent.sessions[rec["id"]]
    s.set_state("exited", confidence="tick")
    for k, v in over.items():
        setattr(s, k, v)
    return rec["id"]


async def test_an_ended_unattended_record_is_closed_with_the_ticks_word(agent, tmp_path):
    await park_ticks(agent)
    a = await _ended(agent, tmp_path, "a")
    got = await agent.rpc_close(a, closer=CLOSER, if_ended=True)
    assert got["state"] == "closed" and not got.get("left")
    assert agent.sessions[a].closer["why"] == CLOSER["why"]


@pytest.mark.parametrize(
    "over",
    [
        {"state": "idle"},  # resumed since the pass read it
        {"unattended": False},  # taken over
        {"suspended": {"at": "x", "by": "person", "why": "alarm"}},
        {"moving": {"at": "x", "from": "l1", "to": "l2"}},
    ],
)
async def test_a_record_that_moved_since_the_pass_read_it_is_left_and_changed_in_nothing(agent, tmp_path, over):
    await park_ticks(agent)
    a = await _ended(agent, tmp_path, "a", **over)
    before = agent.sessions[a].to_dict()
    got = await agent.rpc_close(a, closer=CLOSER, if_ended=True)
    assert got["left"] is True and agent.sessions[a].to_dict() == before


async def test_a_closed_record_is_left_and_its_reap_is_not_run_again(agent, tmp_path, monkeypatch):
    await park_ticks(agent)
    a = await _ended(agent, tmp_path, "a")
    await agent.rpc_close(a)
    reaped = []

    async def again(s, reap):
        reaped.append(s.id)
        return False

    monkeypatch.setattr(agent, "_reap_again", again)
    got = await agent.rpc_close(a, closer=CLOSER, if_ended=True)
    assert got["left"] is True and reaped == [] and agent.sessions[a].closer["by"] == "person"


async def test_if_ended_is_the_homes_word_a_session_cannot_send_it(agent, tmp_path):
    await park_ticks(agent)
    a = await _ended(agent, tmp_path, "a")
    with pytest.raises(RpcError, match="if_ended"):
        await agent.rpc_close(a, caller="ao-some-worker", if_ended=True)
    assert agent.sessions[a].state == "exited"


async def test_a_node_takes_if_ended_from_the_homes_act(agent, tmp_path):
    await park_ticks(agent)
    a = await _ended(agent, tmp_path, "a", state="idle")
    got = await agent._act({"rpc": "close", "params": {"id": a, "closer": CLOSER, "if_ended": True}, "caller": None})
    assert got["result"]["left"] is True and agent.sessions[a].state == "idle"


def _node_record(agent) -> Session:
    w = Session(id="ao-w", name="build-td-7", kind="agent", adapter="claude-code", dir="/tmp", host="node")
    w.unattended, w.team, w.state, w.lane = True, "t", "exited", ["TD-7"]
    w.closed_for = {"why": "mark"}
    agent.remote = {"node": {"ao-w": w}}
    return w


class Mux:
    def __init__(self, result) -> None:
        self.sent: list[dict] = []
        self.result = result

    async def request(self, name, timeout=None, **kw):
        self.sent.append(kw["params"])
        return {"result": self.result, "record": None}


async def test_the_home_sends_if_ended_to_a_node_at_its_build_and_a_left_reply_leaves_its_copy(agent, monkeypatch):
    await park_ticks(agent)
    w = _node_record(agent)
    monkeypatch.setattr(containers, "home_build", lambda: "b1")
    agent.links["node"] = {"up": True, "build": "b1"}
    mux = Mux({"id": "ao-w", "left": True})
    monkeypatch.setattr(agent, "_node_mux", lambda host: mux)
    got = await agent._route_act("close", {"id": "ao-w@node", "closer": CLOSER, "if_ended": True}, None, "node")
    assert got["left"] is True and mux.sent[-1]["if_ended"] is True and mux.sent[-1]["id"] == "ao-w"
    assert w.closed_for == {"why": "mark"} and w.closer is None, "no closed_for cleared, no closer on a left reply"
    # the request itself leaves `closed_for` as it was: read while it is out
    seen: list = []
    send = mux.request

    async def watching(name, timeout=None, **kw):
        seen.append(w.closed_for)
        return await send(name, timeout=timeout, **kw)

    mux.request = watching
    mux.result = {"id": "ao-w", "state": "closed"}
    await agent._route_act("close", {"id": "ao-w@node", "closer": CLOSER, "if_ended": True}, None, "node")
    assert seen == [{"why": "mark"}] and w.closer["by"] == "tick"  # a close the node took stamps the home's copy


async def test_a_failed_request_leaves_the_homes_copy_alone(agent, monkeypatch):
    from sessionorc import link

    await park_ticks(agent)
    w = _node_record(agent)
    monkeypatch.setattr(containers, "home_build", lambda: "b1")
    agent.links["node"] = {"up": True, "build": "b1"}

    class Down:
        async def request(self, name, timeout=None, **kw):
            raise link.LinkError("down")

    monkeypatch.setattr(agent, "_node_mux", lambda host: Down())
    with pytest.raises(RpcError):
        await agent._route_act("close", {"id": "ao-w@node", "closer": CLOSER, "if_ended": True}, None, "node")
    assert w.closed_for == {"why": "mark"} and w.closer is None


@pytest.mark.parametrize("theirs", ["b0", None])
async def test_a_node_at_another_build_is_skipped_and_sent_nothing(agent, monkeypatch, theirs):
    await park_ticks(agent)
    w = _node_record(agent)
    monkeypatch.setattr(containers, "home_build", lambda: "b1")
    agent.links["node"] = {"up": True, **({"build": theirs} if theirs else {})}
    mux = Mux({})
    monkeypatch.setattr(agent, "_node_mux", lambda host: mux)
    got = await agent._route_act("close", {"id": "ao-w@node", "closer": CLOSER, "if_ended": True}, None, "node")
    assert got == {"id": "ao-w@node", "left": True, "skipped": "build"} and mux.sent == []
    assert w.closed_for == {"why": "mark"} and w.closer is None


async def test_a_session_cannot_route_if_ended_to_a_node(agent, monkeypatch):
    await park_ticks(agent)
    _node_record(agent)
    with pytest.raises(RpcError, match="if_ended"):
        await agent._route_act("close", {"id": "ao-w@node", "if_ended": True}, "ao-mgr", "node")
