"""TD-2603, design §4.4 *A push builds the records that changed*: a node's report to its home and the home's intent to
each linked node build the records marked since the last push alone, from marks of their own kept whether or not
anything subscribes, and every record at the tick's push and a link's first."""

from __future__ import annotations

import asyncio
import contextlib
import socket
from collections import Counter

import pytest
from conftest import park_ticks, wait_for
from test_link import FakeMux

from sessionorc import agent_link, hosts, link
from sessionorc.models import Session

pytestmark = pytest.mark.integration


def node_records(agent, n: int) -> list[Session]:
    out = []
    for i in range(n):
        s = Session(id=f"ao-r{i}", name=f"r{i}", kind="agent", adapter="claude-code", dir="/tmp/x", host=agent.host)
        agent.sessions[s.id] = s
        agent.store.save(s)
        out.append(s)
    return out


def count_reported(monkeypatch) -> Counter:
    """The records a node's report (or snapshot) builds, by id."""
    built: Counter = Counter()
    real = agent_link._urgent

    def urgent(s):
        built[s.id] += 1
        return real(s)

    monkeypatch.setattr(agent_link, "_urgent", urgent)
    return built


def reported(mux: FakeMux) -> list[str]:
    return [r["id"] for method, params in mux.sent if method == "report" for r in params["records"]]


async def test_a_hook_on_a_nodes_session_builds_that_record_alone_in_its_report_across_a_link_that_drops(
    agent, monkeypatch
):
    await park_ticks(agent)
    agent.mode, agent.home = "node", "kmaster"
    recs = node_records(agent, 5)
    built = count_reported(monkeypatch)
    try:
        for _ in range(2):  # the link up, then dropped and back
            mux = FakeMux()
            agent._home_mux = mux
            await agent._send_snapshot(mux)
            await agent._push_changes()
            assert built == Counter({s.id: 2 for s in recs}), "the snapshot, then the link's first report: all"
            built.clear()
            await agent.rpc_hook(recs[1].id, state="idle")
            assert built == Counter({recs[1].id: 1})
            assert reported(mux) == [recs[1].id]  # a state move is urgent: told at once
            built.clear()
            await agent._push_changes()  # nothing marked: nothing built
            assert built == Counter()
            # the link drops: what a hook marks while it is down is taken and dropped, and the next link's snapshot
            # carries it
            agent._home_mux, agent._snapshot_sent = None, False
            await agent.rpc_hook(recs[1].id, state="working")
            assert built == Counter()
            assert agent._report_marks == set()
    finally:
        for s in recs:
            agent.sessions.pop(s.id, None)


async def test_a_change_the_report_holds_back_is_carried_by_the_ticks_push(agent, monkeypatch):
    """A record that moved but not urgently is told at most every `REPORT_EVERY`: the push that held it back dropped
    its mark, and the tick's push, which builds every record, carries it once it is due."""
    await park_ticks(agent)
    agent.mode, agent.home = "node", "kmaster"
    (s,) = node_records(agent, 1)
    try:
        mux = FakeMux()
        agent._home_mux = mux
        await agent._send_snapshot(mux)
        await agent._push_changes()
        s.tail = ["new"]
        agent.store.save(s)
        await agent._push_changes()
        assert reported(mux) == [], "not urgent, and told within REPORT_EVERY"
        assert agent._report_marks == set(), "the mark is dropped"
        monkeypatch.setattr(agent_link, "REPORT_EVERY", 0.0)
        await agent._push_changes()
        assert reported(mux) == [], "nothing marked: the change waits for the tick"
        agent._mark_whole()
        agent._mark_links_whole()  # what the tick's end does
        await agent._push_changes()
        assert reported(mux) == [s.id]
    finally:
        agent.sessions.pop(s.id, None)


async def test_a_record_forgotten_on_a_node_is_told_gone_with_nothing_marked(agent):
    await park_ticks(agent)
    agent.mode, agent.home = "node", "kmaster"
    a, b = node_records(agent, 2)
    try:
        mux = FakeMux()
        agent._home_mux = mux
        await agent._send_snapshot(mux)
        await agent._push_changes()
        del agent.sessions[b.id]
        await agent._push_changes()
        assert ("gone", {"ids": [b.id]}) in mux.sent
    finally:
        agent.sessions.pop(a.id, None)


# -- the home's intent to a node -------------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def a_link(agent, monkeypatch, told: list, host: str = "laptop"):
    """A node's end of a link served by the home's `_serve_link`, over a socket pair, which keeps the intent it is
    pushed in `told`; `laptop` is under `nodes:`."""
    monkeypatch.setattr(hosts, "nodes", lambda: {host: {}})
    a, b = socket.socketpair(socket.AF_UNIX)
    r, wr = await asyncio.open_unix_connection(sock=a, limit=link.FRAME_LIMIT)
    serve = asyncio.create_task(agent._serve_link({"host": host}, r, wr))
    r2, w2 = await asyncio.open_unix_connection(sock=b, limit=link.FRAME_LIMIT)

    async def handler(method, params):
        if method == "intent":
            told.extend(x["id"] for x in params["records"])
            return None
        if method == "settings":
            return None
        raise link.LinkError(f"unknown link method {method!r}")

    node = link.Mux(r2, w2, handler)
    run = asyncio.ensure_future(node.run())
    try:
        yield node
    finally:
        node.close()
        await asyncio.gather(run, serve, return_exceptions=True)


def count_intent(agent, monkeypatch) -> Counter:
    """The records the home's intent builds, by id."""
    built: Counter = Counter()
    real = agent._intent_item

    def item(host, rid, r):
        built[rid] += 1
        return real(host, rid, r)

    monkeypatch.setattr(agent, "_intent_item", item)
    return built


def laptop_record(rid: str, **kw) -> dict:
    base = {"id": rid, "name": rid, "kind": "agent", "adapter": "claude-code", "dir": f"/tmp/{rid}", "host": "laptop"}
    return base | kw


async def test_a_hook_on_a_nodes_session_builds_that_record_alone_in_the_homes_intent_across_a_link_that_drops(
    agent, monkeypatch
):
    await park_ticks(agent)
    ids = [f"ao-x-{i}" for i in range(5)]
    built = count_intent(agent, monkeypatch)

    async def linked(hour: int) -> None:
        told: list[str] = []
        async with a_link(agent, monkeypatch, told) as node:
            await node.request("hello", timeout=10, protocol=link.PROTOCOL, host="laptop")
            await node.request("snapshot", timeout=10, records=[laptop_record(rid) for rid in ids])
            assert await wait_for(lambda: sorted(told) == ids), told  # the link's first intent: all
            assert built == Counter({rid: 1 for rid in ids})
            built.clear()
            # a hook on the node's session reaches the home as its report: its copy is saved, and marked
            await node.notify("report", records=[laptop_record(ids[2], state="idle")])
            assert await wait_for(lambda: built == Counter({ids[2]: 1})), built
            agent.remote["laptop"][ids[3]].run_until = f"2026-12-09T{hour}:00:00Z"  # a home-owned field
            agent._save(agent.remote["laptop"][ids[3]])  # its save marks it
            await agent._push_changes()
            assert await wait_for(lambda: told[-1:] == [ids[3]]), told
            assert built == Counter({ids[2]: 1, ids[3]: 1})
            built.clear()
            await agent._push_changes()
            assert built == Counter(), "nothing marked: nothing built"
        assert await wait_for(lambda: "laptop" not in agent._link_muxes or agent._link_muxes["laptop"].closed)
        built.clear()

    await linked(12)
    await linked(13)  # the link dropped and back: its first intent builds them all again, then the marked alone
    # while no node is linked the marks are taken and dropped
    agent._save(agent.remote["laptop"][ids[0]])
    await agent._push_changes()
    assert agent._intent_marks == {} and built == Counter()


async def test_the_ticks_push_builds_every_record_of_each_linked_node_once(agent, monkeypatch):
    await park_ticks(agent)
    ids = [f"ao-x-{i}" for i in range(4)]
    built = count_intent(agent, monkeypatch)
    told: list[str] = []
    async with a_link(agent, monkeypatch, told) as node:
        await node.request("hello", timeout=10, protocol=link.PROTOCOL, host="laptop")
        await node.request("snapshot", timeout=10, records=[laptop_record(rid) for rid in ids])
        assert await wait_for(lambda: sorted(told) == ids), told
        built.clear()
        agent._mark_whole()
        agent._mark_links_whole()  # what the tick's end does
        await agent._push_changes()
        assert built == Counter({rid: 1 for rid in ids})
