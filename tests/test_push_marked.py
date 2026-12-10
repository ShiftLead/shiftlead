"""TD-2588, design §4.4 *A push builds the records that changed*: a push builds the records marked where their file is
written or they are added, and every record at the tick's end, a subscribe, a link's change (up, down, refused, a
node's reach, the supervisor's word, a forgotten host, a node's link to its home) and after the host record or the
settings file is saved."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import threading
from collections import Counter
from datetime import UTC, datetime

import pytest
from conftest import park_ticks, wait_for

from sessionorc import containers, hosts, link
from sessionorc import settings as settings_mod
from sessionorc.models import Session

pytestmark = pytest.mark.integration


class Writer:
    """A subscriber whose first `drain` waits while `hold` is clear."""

    def __init__(self) -> None:
        self.hold = asyncio.Event()
        self.hold.set()
        self.lines: list[dict] = []
        self.waiting = 0
        self.aborted = False
        self.transport = self

    def abort(self) -> None:
        self.aborted = True

    def write(self, data: bytes) -> None:
        self.lines.append(json.loads(data))

    async def drain(self) -> None:
        self.waiting += 1
        if self.waiting == 1:
            await self.hold.wait()

    def close(self) -> None:
        pass

    def told(self) -> list[str]:
        return [x["session"]["id"] for x in self.lines if x.get("event") == "session"]


def records(agent, n: int) -> list[Session]:
    out = []
    for i in range(n):
        s = Session(id=f"ao-m{i}", name=f"m{i}", kind="interactive", adapter="shell", dir="", host=agent.host)
        agent.sessions[s.id] = s
        agent.store.save(s)
        out.append(s)
    return out


def count_builds(agent, monkeypatch) -> Counter:
    built: Counter = Counter()
    real = agent._view

    def view(s, **kw):
        built[s.id] += 1
        return real(s, **kw)

    monkeypatch.setattr(agent, "_view", view)
    return built


async def subscribed(agent, n: int) -> tuple[Writer, list[Session]]:
    """`n` records and one subscriber told them all, the marks of their making taken."""
    await park_ticks(agent)
    recs = records(agent, n)
    w = Writer()
    agent._subscribers = {w: {}}
    agent._mark_whole()
    await agent._push_changes()
    assert set(w.told()) >= {s.id for s in recs}
    w.lines.clear()
    return w, recs


@pytest.mark.parametrize("n", [3, 40])
async def test_a_hook_on_one_session_builds_that_record_alone(agent, monkeypatch, n):
    w, recs = await subscribed(agent, n)
    built = count_builds(agent, monkeypatch)
    await agent.rpc_hook(recs[1].id, state="working")
    assert built == Counter({recs[1].id: 1})
    assert w.told() == [recs[1].id]


async def test_the_ticks_save_of_last_tick_is_quiet_and_its_push_builds_every_record_once(agent, monkeypatch):
    w, recs = await subscribed(agent, 5)
    built = count_builds(agent, monkeypatch)
    agent._note_tick(datetime.now(UTC))
    assert agent._whole_due is False, "a save of `last_tick` alone makes no push whole"
    await agent._push_changes()
    assert sum(built.values()) == 0
    pushed = asyncio.Event()

    async def tick():
        agent._note_tick(datetime.now(UTC))

    real_push = agent._push_changes

    async def push():
        await real_push()
        pushed.set()

    monkeypatch.setattr(agent, "tick", tick)
    monkeypatch.setattr(agent, "_push_changes", push)
    loop = asyncio.create_task(agent._tick_loop())
    try:
        await asyncio.wait_for(pushed.wait(), 5)
    finally:
        loop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await loop
    assert {s.id: built[s.id] for s in recs} == {s.id: 1 for s in recs}


@pytest.mark.parametrize("how", ["host", "settings", "settings-in-a-thread"])
async def test_a_save_of_the_host_record_or_the_settings_tells_every_card_at_the_reply(agent, monkeypatch, how):
    """A Start, a Stop or a Switch writes the host record: the word a card derives from it is on every card."""
    w, recs = await subscribed(agent, 4)
    real = agent._view
    monkeypatch.setattr(agent, "_view", lambda s, **kw: {**real(s, **kw), "word": agent._host_rec.get("word")})
    agent._host_rec["word"] = "stopping"
    if how == "host":
        agent.host_store.save(agent._host_rec)
    elif how == "settings":
        settings_mod.save({"x": 1})
    else:
        t = threading.Thread(target=settings_mod.save, args=({"x": 2},))
        t.start()
        t.join()
    await agent._push_changes()
    told = {x["session"]["id"]: x["session"].get("word") for x in w.lines if x.get("event") == "session"}
    assert {s.id: told.get(s.id) for s in recs} == {s.id: "stopping" for s in recs}


async def test_a_call_whose_mark_another_push_took_replies_after_that_push_has_sent_it(agent):
    w, recs = await subscribed(agent, 2)
    w.waiting = 0
    w.hold.clear()
    recs[0].name = "renamed"
    agent.store.save(recs[0])
    first = asyncio.create_task(agent._push_changes())
    assert await wait_for(lambda: w.waiting == 1)
    assert agent._marks == set(), "the first push took the mark"
    second = asyncio.create_task(agent._push_changes())  # the call that marked it, replying
    await asyncio.sleep(0.05)
    assert not second.done(), "its reply waits on the push that holds its mark"
    w.hold.set()
    await asyncio.gather(first, second)
    assert w.told() == [recs[0].id]


async def test_fifty_concurrent_pushing_calls_build_each_marked_record_at_most_twice(agent, monkeypatch):
    w, recs = await subscribed(agent, 50)
    built = count_builds(agent, monkeypatch)

    async def call(s: Session) -> None:
        s.tail = ["changed"]
        agent.store.save(s)
        await agent._push_changes()

    await asyncio.gather(*(call(s) for s in recs))
    assert set(built) == {s.id for s in recs} and max(built.values()) <= 2
    assert sorted(set(w.told())) == sorted(s.id for s in recs)


async def test_a_record_changed_while_a_push_waits_is_told_by_the_next(agent):
    w, recs = await subscribed(agent, 2)
    w.waiting = 0
    w.hold.clear()
    recs[0].tail = ["one"]
    agent.store.save(recs[0])
    first = asyncio.create_task(agent._push_changes())
    assert await wait_for(lambda: w.waiting == 1)
    recs[0].tail = ["two"]
    agent.store.save(recs[0])
    w.hold.set()
    await first
    await agent._push_changes()
    assert [x["session"]["tail"] for x in w.lines] == [["one"], ["two"]]


async def test_the_marks_and_the_flag_of_a_cancelled_push_are_put_back(agent):
    w, recs = await subscribed(agent, 2)
    w.waiting = 0
    w.hold.clear()
    recs[0].tail = ["changed"]
    agent.store.save(recs[0])
    agent._mark_whole()
    push = asyncio.create_task(agent._push_changes())
    assert await wait_for(lambda: w.waiting == 1)
    push.cancel()
    with pytest.raises(asyncio.CancelledError):
        await push
    assert agent._marks == {(agent.host, recs[0].id)} and agent._whole_due is True


async def test_the_marks_of_a_failed_push_are_put_back(agent, monkeypatch):
    w, recs = await subscribed(agent, 2)
    recs[1].tail = ["changed"]
    agent.store.save(recs[1])

    def fails(marks):
        raise RuntimeError("a build that breaks")

    monkeypatch.setattr(agent, "_marked_views", fails)
    with pytest.raises(RuntimeError):
        await agent._push_changes()
    assert agent._marks == {(agent.host, recs[1].id)} and agent._whole_due is False
    monkeypatch.undo()
    await agent._push_changes()
    assert w.told() == [recs[1].id] and agent._marks == set()


async def test_with_nothing_subscribed_the_marks_are_dropped_and_the_next_subscribe_is_whole(agent, monkeypatch):
    await park_ticks(agent)
    recs = records(agent, 3)
    agent._mark_whole()
    await agent._push_changes()
    assert agent._marks == set() and agent._whole_due is False
    built = count_builds(agent, monkeypatch)
    from sessionorc.client import LocalClient

    async with LocalClient() as sub:
        await sub.call("subscribe")
        assert await wait_for(lambda: all(built[s.id] for s in recs))


async def test_a_mark_of_a_record_gone_is_skipped(agent):
    w, recs = await subscribed(agent, 2)
    agent.store.save(recs[0])
    del agent.sessions[recs[0].id]
    await agent._push_changes()
    assert w.told() == []


async def test_what_nothing_marks_is_told_at_the_ticks_end(agent, monkeypatch):
    w, recs = await subscribed(agent, 2)
    recs[0].tail = ["unsaved"]  # changed in memory, its file not written: nothing marks it
    await agent._push_changes()
    assert w.told() == []
    monkeypatch.setattr(agent, "tick", lambda: asyncio.sleep(0))
    loop = asyncio.create_task(agent._tick_loop())
    try:
        assert await wait_for(lambda: recs[0].id in w.told())
    finally:
        loop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await loop
    assert w.told() == [recs[0].id]


# -- a link's change, a node's reach and the supervisor's word are on every card: their push is whole ---------------
# A whole push builds every record and sends each subscriber only those whose view it was not yet told, so these
# count the builds: a push the change did not make whole builds nothing, nothing here being marked.


def whole(built: Counter, recs: list[Session]) -> bool:
    return all(built[s.id] for s in recs)


@contextlib.asynccontextmanager
async def a_link(agent, monkeypatch, host: str = "laptop"):
    """A node's end of a link served by the home's `_serve_link`, over a socket pair; `laptop` is under `nodes:`."""
    monkeypatch.setattr(hosts, "nodes", lambda: {host: {}})
    a, b = socket.socketpair(socket.AF_UNIX)
    r, wr = await asyncio.open_unix_connection(sock=a, limit=link.FRAME_LIMIT)
    serve = asyncio.create_task(agent._serve_link({"host": host}, r, wr))
    r2, w2 = await asyncio.open_unix_connection(sock=b, limit=link.FRAME_LIMIT)

    async def nothing(method, params):
        raise link.LinkError(f"unknown link method {method!r}")

    node = link.Mux(r2, w2, nothing)
    run = asyncio.ensure_future(node.run())
    try:
        yield node, serve
    finally:
        node.close()
        await asyncio.gather(run, serve, return_exceptions=True)


async def test_a_link_that_comes_up_and_goes_down_is_pushed_whole(agent, monkeypatch):
    _w, recs = await subscribed(agent, 3)
    built = count_builds(agent, monkeypatch)
    async with a_link(agent, monkeypatch) as (node, serve):
        await node.request("hello", timeout=10, protocol=link.PROTOCOL, host="laptop")
        assert agent.links["laptop"]["up"] is True
        assert whole(built, recs), "the hello's own push is whole"
        built.clear()
        node.close()
        await asyncio.wait_for(serve, 10)
    assert agent.links["laptop"]["up"] is False
    assert whole(built, recs), "the push as it goes down is whole"


async def test_a_refused_hello_marks_the_next_push_whole(agent, monkeypatch):
    _w, recs = await subscribed(agent, 3)
    built = count_builds(agent, monkeypatch)
    async with a_link(agent, monkeypatch) as (node, _serve):
        with pytest.raises(link.LinkError, match="link protocol 0 here"):
            await node.request("hello", timeout=10, protocol=0, host="laptop")
    assert agent.links["laptop"]["why"].startswith("refused: ")
    await agent._push_changes()
    assert whole(built, recs)


async def test_a_container_nodes_reach_is_pushed_whole(agent, monkeypatch):
    _w, recs = await subscribed(agent, 3)
    built = count_builds(agent, monkeypatch)
    monkeypatch.setattr(containers, "container_nodes", lambda: {"laptop": object()})
    monkeypatch.setattr(containers, "observe_reach", lambda n, r: {"container": "c1"})
    monkeypatch.setattr(agent, "container_runner", lambda: None)
    agent.links["laptop"] = {"up": True, "since": "t", "why": "linked"}
    await agent._note_reach("laptop")
    assert agent.links["laptop"]["reach"] == {"container": "c1"}
    assert whole(built, recs)


async def test_the_supervisors_word_and_a_forgotten_host_are_pushed_whole(agent, monkeypatch):
    _w, recs = await subscribed(agent, 3)
    built = count_builds(agent, monkeypatch)
    agent._supervised("laptop", {"attempts": 0}, "starting it", failed=False)
    assert await wait_for(lambda: whole(built, recs))
    built.clear()
    await agent.rpc_forget_host("laptop")
    assert whole(built, recs)


async def test_a_nodes_link_to_its_home_changing_marks_the_next_push_whole(tmp_path, monkeypatch):
    from test_link import node_agent

    async with node_agent(tmp_path, monkeypatch, ["false"]) as node:
        assert await wait_for(lambda: node.home_link["why"].startswith("ssh failed"), timeout=10.0, step=0.05)
        _w, recs = await subscribed(node, 3)
        built = count_builds(node, monkeypatch)

        async def pushed_whole() -> bool:  # the dialer tries again with backoff; each attempt's word is on every card
            await node._push_changes()
            return whole(built, recs)

        assert await wait_for(pushed_whole, timeout=10.0, step=0.05)
