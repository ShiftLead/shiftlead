"""TD-2507, design §4.6 *The sweeps wait out the start*: the hourly sweep and the gate sweep run no sooner than
`START_QUIET` after the service starts, so a restart's first minutes are the pages'."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from conftest import park_ticks

from sessionorc import agent as agent_mod
from sessionorc import agent_common, gatesweep

pytestmark = pytest.mark.integration


async def test_the_hourly_sweep_waits_out_the_start_and_runs_after_it(agent, monkeypatch):
    await park_ticks(agent)
    if agent._prune_task is not None:
        await agent._prune_task  # the fixture's own first pass
    ran: list[int] = []
    monkeypatch.setattr(agent, "_prune_runs", lambda *a, **k: ran.append(1))
    agent._pruned_at = datetime.min.replace(tzinfo=UTC)
    agent._quiet_until = time.monotonic() + 600
    await agent.tick()
    assert ran == [] and agent._pruned_at == datetime.min.replace(tzinfo=UTC)
    agent._quiet_until = time.monotonic() - 1
    await agent.tick()
    await agent._prune_task
    assert ran == [1]


async def test_the_gate_sweep_waits_out_the_start_and_runs_after_it(agent, monkeypatch):
    await park_ticks(agent)
    if agent._sweep_task is not None:
        await agent._sweep_task
    ran: list[int] = []

    async def sweep(today):
        ran.append(1)

    monkeypatch.setattr(agent, "_sweep_pass", sweep)
    monkeypatch.setattr(agent, "_repos", {"/r": {}})
    monkeypatch.setattr(gatesweep, "due", lambda last, today: True)
    agent._quiet_until = time.monotonic() + 600
    await agent._keep_running(datetime.now(UTC))
    assert agent._sweep_task is None or agent._sweep_task.done()
    assert ran == []
    agent._quiet_until = 0.0
    await agent._keep_running(datetime.now(UTC))
    await agent._sweep_task
    assert ran == [1]


def test_the_service_alone_holds_the_sweeps_back(monkeypatch):
    got: list[float] = []

    async def serve(agent, sock=None):
        got.append(agent._quiet_until - time.monotonic())

    monkeypatch.setattr(agent_mod, "serve_until_signal", serve)
    assert agent_mod.main(["serve"]) == 0
    assert agent_common.START_QUIET - 60 < got[0] <= agent_common.START_QUIET
