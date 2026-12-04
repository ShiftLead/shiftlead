"""TD-2575, design §4.4 *Streaming*: pushes reach each subscriber in the order they were read, a subscriber that takes
nothing is let go, and a tick that fails still pushes."""

from __future__ import annotations

import asyncio
import json

import pytest
from conftest import park_ticks, wait_for

from sessionorc import agent_common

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


def views(agent, monkeypatch, box: dict) -> None:
    monkeypatch.setattr(agent, "_views", lambda: [{"id": "s1", "n": box["n"]}])


def whole(agent):
    """The next push builds every record (`_views`), as the tick's end does (TD-2588)."""
    agent._mark_whole()
    return agent._push_changes()


async def test_a_push_held_by_a_slow_subscriber_never_lands_over_a_newer_one(agent, monkeypatch):
    await park_ticks(agent)
    box = {"n": 1}
    views(agent, monkeypatch, box)
    slow, quick = Writer(), Writer()
    slow.hold.clear()
    agent._subscribers = {slow: {}, quick: {}}
    first = asyncio.create_task(whole(agent))
    assert await wait_for(lambda: slow.waiting == 1)
    box["n"] = 2
    second = asyncio.create_task(whole(agent))
    await asyncio.sleep(0.05)
    slow.hold.set()
    await asyncio.gather(first, second)
    for w in (slow, quick):
        assert [x["session"]["n"] for x in w.lines] == [1, 2]
        assert json.loads(agent._subscribers[w]["s1"])["n"] == 2


async def test_a_subscriber_that_takes_nothing_is_let_go_and_holds_nobody_back(agent, monkeypatch):
    await park_ticks(agent)
    monkeypatch.setattr(agent_common, "SEND_WRITE", 0.1)
    views(agent, monkeypatch, {"n": 1})
    stuck, quick = Writer(), Writer()
    stuck.hold.clear()
    agent._subscribers = {stuck: {}, quick: {}}
    await asyncio.wait_for(whole(agent), 5)
    assert stuck.aborted and list(agent._subscribers) == [quick]
    assert [x["session"]["n"] for x in quick.lines] == [1]


async def test_a_subscriber_that_takes_an_event_now_and_then_is_let_go_too(agent, monkeypatch):
    """Each event inside its own bound, the push past its one."""
    await park_ticks(agent)
    monkeypatch.setattr(agent_common, "PUSH_WRITE", 0.3)
    monkeypatch.setattr(agent, "_views", lambda: [{"id": f"s{i}", "n": i} for i in range(50)])

    class Trickle(Writer):
        async def drain(self) -> None:
            await asyncio.sleep(0.05)

    slow, quick = Trickle(), Writer()
    agent._subscribers = {slow: {}, quick: {}}
    await asyncio.wait_for(whole(agent), 10)
    assert slow.aborted and 0 < len(slow.lines) < 50
    assert list(agent._subscribers) == [quick] and len(quick.lines) == 50


async def test_a_push_cut_off_tells_what_it_had_taken_on_the_next(agent, monkeypatch):
    await park_ticks(agent)
    views(agent, monkeypatch, {"n": 1})
    w = Writer()
    w.hold.clear()
    agent._subscribers = {w: {}}
    agent._gone = ["old"]
    push = asyncio.create_task(whole(agent))
    assert await wait_for(lambda: w.waiting == 1)
    push.cancel()
    with pytest.raises(asyncio.CancelledError):
        await push
    assert agent._gone == ["old"] and agent._subscribers[w] == {}
    w.lines.clear()
    await asyncio.wait_for(whole(agent), 5)
    assert [x["event"] for x in w.lines] == ["session", "gone"] and agent._gone == []


async def test_a_tick_that_fails_still_pushes(agent, monkeypatch):
    await park_ticks(agent)
    pushed: list[int] = []

    async def fails():
        raise RuntimeError("a tick that breaks")

    async def push():
        pushed.append(1)

    monkeypatch.setattr(agent, "tick", fails)
    monkeypatch.setattr(agent, "_push_changes", push)
    loop = asyncio.create_task(agent._tick_loop())
    try:
        assert await wait_for(lambda: len(pushed) >= 2)
    finally:
        loop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await loop
