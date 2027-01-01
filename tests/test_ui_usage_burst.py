"""TD-2509 (design §4.4 *Per-session views*): each `usage` event made the events stream's one subscriber
ask the host agent `usage` and `gate` back, a pair of reads per event (`rpc_gate` was 7% of the
2026-11-29 profile). A burst is read once, `USAGE_SETTLE` after its first event, off the subscription's
path; an event that lands while that read runs is read once more after it, never lost."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from conftest import wait_for
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from shiftlead.ui.fanout import Fanout, Stream

pytestmark = pytest.mark.unit


def client(monkeypatch, tmp_path, pushed, reads):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    from shiftlead.ui import app as ui
    from shiftlead.ui import fanout

    runs: list[fanout.Run] = []
    real_init = fanout.Run.__init__

    def init(self, *a, **k):
        real_init(self, *a, **k)
        runs.append(self)

    monkeypatch.setattr(fanout.Run, "__init__", init)
    monkeypatch.setattr(ui, "USAGE_SETTLE", 0.2)

    class Fake:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def call(self, method, **kw):
            reads.append(method)
            return {"inbox": {"entries": []}, "list": []}.get(method, {})

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            for ev in pushed:
                yield ev
            # open until the coalesced read has run and sent what it read, never a fixed sleep
            end = time.monotonic() + 10
            await asyncio.sleep(0.05)
            while any(r._soon for r in runs) and time.monotonic() < end:
                await asyncio.sleep(0.02)

    monkeypatch.setattr(ui, "LocalClient", Fake)
    return TestClient(ui.create_app())


def received(c):
    got = []
    with c.websocket_connect("/events") as ws:
        try:
            while True:
                if (ev := json.loads(ws.receive_text())).get("event") != "counts":
                    got.append(ev)
        except WebSocketDisconnect:
            pass
    return got


def test_a_burst_of_usage_events_costs_one_pair_of_reads(tmp_path, monkeypatch):
    pushed = [{"event": "usage", "profile": p, "usage": None} for p in ("a", "b", "a", "b", "a", "c")]
    reads: list[str] = []
    evs = received(client(monkeypatch, tmp_path, pushed, reads))
    # the run's seed reads `usage` once; the six events, one `usage` and one `gate` between them
    assert reads.count("usage") == 2 and reads.count("gate") == 1
    # each profile told of redraws the account it was on (none known here: its own name), once
    assert sorted(e["account"] for e in evs if e["event"] == "usage") == ["a", "b", "c"]


async def test_soon_runs_once_for_a_burst_and_once_more_for_a_call_during_the_run():  # noqa: C901 — TD-3730
    events: asyncio.Queue = asyncio.Queue()
    ran: list[int] = []
    gate = asyncio.Event()

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def subscribe(self, omit=None, answered=None):
            if answered:
                answered()
            while (ev := await events.get()) is not None:
                yield ev

    async def work(run) -> None:
        ran.append(len(ran))
        if len(ran) == 1:
            await gate.wait()  # a read still running when the next event lands

    async def step(run, ev) -> None:
        run.soon("k", lambda: work(run), 0.05)

    async def seed():
        return {}

    async def regroup(st):
        return {}

    f = Fanout(lambda: Client(), seed, step, regroup)

    class Sock:
        async def send_text(self, text):
            pass

    s = Stream(Sock())
    f.join(s)
    for _ in range(5):
        await events.put({"event": "usage"})
    assert await wait_for(lambda: ran == [0], timeout=2.0, step=0.01)
    for _ in range(3):  # three while the first run reads: one run more after it, not three
        await events.put({"event": "usage"})
    await asyncio.sleep(0.1)
    gate.set()
    assert await wait_for(lambda: ran == [0, 1] and not f.run._soon, timeout=2.0, step=0.01)
    await asyncio.sleep(0.1)
    assert ran == [0, 1]
    # a run that ends cancels what is still waiting
    await events.put({"event": "usage"})
    run = f.run
    assert await wait_for(lambda: run._beside, timeout=2.0, step=0.01)
    f.leave(s)
    assert await wait_for(lambda: run.task.done() and not run._beside, timeout=2.0, step=0.01)
    assert ran == [0, 1]
