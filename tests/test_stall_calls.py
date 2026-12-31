"""TD-4436, design §4.4 *What the calls and the tick's steps spend is named too* and *What the threads computed is told
beside the sections*: each call, each tick step, the answers' text and three of the tick's tasks are sections of the
loop's account; what a slow call is logged as awaiting goes on through the timer; the told account has the busiest five
calls and steps; and the loop thread's processor time is told apart from the other threads'."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

import pytest
from conftest import park_ticks
from test_agent_gone_client import agent_with_a_parking_call, parked_on_purpose

from sessionorc import stall
from sessionorc.agent_serve import _await_chain
from sessionorc.client import AgentError, LocalClient

pytestmark = pytest.mark.integration


@pytest.fixture
def spent(monkeypatch):
    s = stall.Spent()
    monkeypatch.setattr(stall, "spent", s)
    return s


def sections(spent: stall.Spent) -> dict[str, dict[str, float]]:
    return spent.view()["sections"]


def busy(seconds: float = 0.05) -> None:
    """Hold the thread, computing."""
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        pass


# -- the calls -------------------------------------------------------------------------------------------------------


async def test_each_call_is_a_section_of_its_method_and_each_answers_text_is_replies(agent, spent):
    await park_ticks(agent)
    async with LocalClient() as c:
        await c.call("ping")
        await c.call("ping")
        await c.call("adapters")
        with pytest.raises(AgentError):
            await c.call("no_such_method")
    got = sections(spent)
    calls = {n: r["n"] for n, r in got.items() if n.startswith("call · ")}
    assert calls == {"call · ping": 2, "call · adapters": 1, "call · other": 1}
    assert got["replies"]["n"] == 4


async def test_a_call_that_blocks_by_design_is_in_no_section_on_either_road(agent, spent, tmp_path):
    await park_ticks(agent)
    params = {"wait": {"timeout": 0.1}, "pr_wait": {"root": str(tmp_path), "pr": 1, "timeout": 0.1}}
    async with LocalClient() as c:
        for method, p in params.items():
            with contextlib.suppress(AgentError):
                await c.call(method, **p)
    for method, p in params.items():
        await agent._dispatch({"id": 1, "method": method, "params": p}, link_host="n")
    assert not [n for n in sections(spent) if n.startswith("call · ")]
    assert sections(spent)["replies"]["n"] == 2  # the two on the socket


async def test_a_call_that_pushes_counts_the_push_apart_and_a_cancelled_call_counts_once(agent, spent, monkeypatch):
    await park_ticks(agent)

    async def pushes() -> None:
        busy(0.1)

    async def pushing(req, *, link_host=None):
        await agent._push_changes()
        return {"id": req["id"], "result": None}

    monkeypatch.setattr(agent, "_push_changes_timed", pushes)
    monkeypatch.setattr(agent, "_dispatch_inner", pushing)
    await agent._dispatch({"id": 1, "method": "ping"})
    got = sections(spent)
    assert got["push · call"]["busy"] >= 0.1
    assert got["call · ping"]["n"] == 1 and got["call · ping"]["busy"] < 0.05

    async def parks(req, *, link_host=None):
        await parked_on_purpose(asyncio.Event())

    monkeypatch.setattr(agent, "_dispatch_inner", parks)
    task = asyncio.create_task(agent._dispatch({"id": 2, "method": "paths"}))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert sections(spent)["call · paths"]["n"] == 1


async def test_what_a_call_awaits_is_named_through_every_timed_section(tmp_path, monkeypatch, caplog):
    """The call parks inside a push's section, itself inside the call's: the chain starts at `_dispatch` and ends at
    what parks, for a call past the bound and for a read cancelled when its client goes."""
    monkeypatch.setattr("sessionorc.agent_common.DISPATCH_SLOW", 0.2)
    caplog.set_level(logging.INFO, logger="shiftlead.agent")
    async with agent_with_a_parking_call(tmp_path, monkeypatch) as (a, gate, _seen):

        async def in_a_push() -> None:
            await parked_on_purpose(gate)

        async def parking(req, *, link_host=None):
            await stall.timed("push · call", in_a_push())
            return {"id": req.get("id"), "result": "done"}

        a._dispatch_inner = parking
        task = asyncio.create_task(a._dispatch({"id": 1, "method": "kill"}))
        await asyncio.sleep(0.05)
        chain = _await_chain(task)
        assert chain.startswith("ServeMixin._dispatch (agent_serve.py:"), chain
        assert "in_a_push" in chain and "parked_on_purpose" in chain, chain
        gate.set()
        await task


# -- the tick's steps and tasks --------------------------------------------------------------------------------------


async def test_a_ticks_step_counts_its_own_seconds_before_its_first_wait_too(agent, spent, caplog):
    await park_ticks(agent)
    agent._steps_begin()

    def before_it_waits():
        busy(0.1)
        return asyncio.sleep(0)

    async def tick() -> None:
        assert await agent._step("counting", before_it_waits)

        def raises():
            raise RuntimeError("boom")

        assert not await agent._step("failing", raises)

    await stall.timed("tick", tick())
    got = sections(spent)
    assert got["tick · counting"]["busy"] >= 0.1 and got["tick"]["busy"] < 0.05
    assert got["tick · failing"]["n"] == 1
    assert agent._step_fails["failing"] == {"n": 1, "error": "RuntimeError: boom"}
    assert "the tick: failing failed" in caplog.text


async def test_the_reports_and_the_repos_readings_and_a_homes_step_are_tasks_sections(agent, spent, monkeypatch):
    await park_ticks(agent)

    async def nothing(*_a: object) -> None:
        return None

    for name in ("_derive_reports_inner", "_refresh_repos", "_homes_step"):
        monkeypatch.setattr(agent, name, nothing)
    agent._derive_task = agent._repos_task = None
    await asyncio.gather(*getattr(agent, "_homes_running", {}).values())  # what the ticks had started already

    def counted() -> list[int]:
        got = sections(spent)
        return [got.get(f"task · {n}", {}).get("n", 0) for n in ("reports", "repos", "stage")]

    before = counted()
    agent._due_reports(None)
    agent._due_repos()
    agent._homes_tasks(["/c/alone"], {})
    await asyncio.gather(agent._derive_task, agent._repos_task, *agent._homes_running.values())
    assert [now - was for now, was in zip(counted(), before, strict=True)] == [1, 1, 1]


# -- what the threads computed ---------------------------------------------------------------------------------------


def run_watched(serving, monkeypatch) -> None:
    monkeypatch.setattr(stall, "BEAT", 0.02)
    asyncio.run(stall.watched(serving()))


def test_a_loop_that_computes_shows_in_the_loops_figure_with_no_section_timed(spent, monkeypatch):
    async def serving():
        await asyncio.sleep(0.05)
        busy(0.3)
        await asyncio.sleep(0.05)

    run_watched(serving, monkeypatch)
    view = spent.view()
    assert view["computed"]["loop"]["busy"] >= 0.3 and view["computed"]["others"]["busy"] < 0.15
    assert not view["sections"]


def test_a_worker_thread_that_computes_shows_in_the_others_figure_alone(spent, monkeypatch):
    async def serving():
        await asyncio.sleep(0.05)
        await asyncio.to_thread(busy, 0.3)
        await asyncio.sleep(0.05)

    run_watched(serving, monkeypatch)
    computed = spent.view()["computed"]
    assert computed["others"]["busy"] >= 0.25 and computed["loop"]["busy"] < 0.15


def test_what_was_computed_leaves_the_account_after_the_hour_and_is_told_in_words():
    now = [0.0]
    spent = stall.Spent(clock=lambda: now[0])
    now[0] = 100.0
    spent.computed(30.0, 57.0)
    view = spent.view()
    assert view["computed"] == {"loop": {"busy": 30.0, "share": 0.3}, "others": {"busy": 57.0, "share": 0.57}}
    head = "last 2 min: 0 late beats · computed: loop 30.0%, other threads 57.0%"
    assert stall.words(view).startswith(f"{head} · threads: ")
    assert "computed" not in stall.words({"window": 60, "late": {"n": 0}, "sections": {}})  # an older host agent
    now[0] = 100.0 + stall.WINDOW + stall.BUCKET
    assert "computed" not in spent.view()


# -- what is told ----------------------------------------------------------------------------------------------------


def seven_of_each() -> stall.Spent:
    now = [0.0]
    spent = stall.Spent(clock=lambda: now[0])
    now[0] = 100.0
    for i in range(1, 8):
        spent.add(f"call · c{i}", float(i))
        spent.add(f"tick · t{i}", float(i))
    spent.add("call · c1", 1.0)
    for i in range(2, 8):  # the rest of the calls outweighs any one of the five
        spent.add(f"call · extra{i}", 1.9)
    for name in ("tick", "task · stage", "push · call", "push · tick", "replies", "queue"):
        spent.add(name, 0.5)
    return spent


def test_the_five_busiest_calls_and_steps_are_told_and_the_others_added_together():
    view = seven_of_each().view()
    picked = stall.pick(view)["sections"]
    assert len(view["sections"]) == 26
    calls = [n for n in picked if n.startswith("call · ")]
    assert calls == ["call · c7", "call · c6", "call · c5", "call · c4", "call · c3", "call · the rest"]
    steps = [n for n in picked if n.startswith("tick · ")]
    assert steps == ["tick · t7", "tick · t6", "tick · t5", "tick · t4", "tick · t3", "tick · the rest"]
    assert set(picked) - set(calls) - set(steps) == {
        "tick",
        "task · stage",
        "push · call",
        "push · tick",
        "replies",
        "queue",
    }
    rest = picked["call · the rest"]
    assert (rest["n"], round(rest["busy"], 1), rest["longest"]) == (9, 15.4, 2.0)
    assert rest["busy"] > picked["call · c7"]["busy"]
    assert rest["share"] == pytest.approx(rest["busy"] / 100)
    assert picked["tick · the rest"]["n"] == 2
    assert stall.pick(stall.pick(view)) == stall.pick(view)
    assert stall.words(stall.pick(view)) == stall.words(view)


def test_five_or_fewer_of_a_kind_have_no_rest():
    spent = stall.Spent()
    for i in range(5):
        spent.add(f"call · c{i}", 1.0)
    assert "call · the rest" not in stall.pick(spent.view())["sections"]


async def test_the_served_loop_is_picked_and_made_once_in_ten_seconds(agent, monkeypatch):
    await park_ticks(agent)
    made: list[int] = []
    spent = seven_of_each()
    view = spent.view

    def counting():
        made.append(1)
        return view()

    monkeypatch.setattr(spent, "view", counting)
    monkeypatch.setattr(stall, "spent", spent)
    agent._loop_kept = None
    async with LocalClient() as c:
        first = (await c.call("host"))["loop"]
        second = (await c.call("host"))["loop"]
    assert made == [1] and first == second
    assert "call · the rest" in first["sections"] and "tick · the rest" in first["sections"]
    agent._loop_kept = (time.monotonic() - stall.LOOP_KEPT, first)
    async with LocalClient() as c:
        await c.call("host")
    assert len(made) == 2
