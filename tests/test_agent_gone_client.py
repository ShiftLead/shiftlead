"""A call whose client has gone (design §4.4 *A call whose client has gone*, TD-2490).

On 2026-11-29 the host agent held 947 connections whose client had gone, each parked in a call that never ended,
until it ran out of descriptors and refused every caller. These hold the release: the connection is looked at while
its call runs, a read whose client has gone is cancelled, an act runs on with its reply dropped, a half-closed client
is still answered, and a call that parks is logged with what it awaits.

In-process, on a private tmux server and a temp home, as `test_agent_restart` runs the agent."""

import asyncio
import contextlib
import json
import logging

import pytest
from conftest import kill_private_server, private_socket_name, wait_for

from sessionorc import paths
from sessionorc.agent import HostAgent
from sessionorc.tmux import Tmux

pytestmark = pytest.mark.integration


async def parked_on_purpose(gate: asyncio.Event) -> None:
    """The call that parks, by a name the slow call's log line must carry."""
    await gate.wait()


@contextlib.asynccontextmanager
async def agent_with_a_parking_call(tmp_path, monkeypatch):
    """An agent whose `disk` (a read) and `kill` (an act) park until `gate` is set; every other method is served."""
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("sessionorc.agent_common.DISPATCH_POLL", 0.05)
    tmux = Tmux(socket_name=private_socket_name())
    a = HostAgent(tmux=tmux)
    gate = asyncio.Event()
    seen: dict[str, str] = {}
    served = a._dispatch_inner

    async def dispatch_inner(req, *, link_host=None):
        name = req.get("method")
        if name not in ("disk", "kill"):
            return await served(req, link_host=link_host)
        seen[name] = "started"
        try:
            await parked_on_purpose(gate)
        except asyncio.CancelledError:
            seen[name] = "cancelled"
            raise
        seen[name] = "ended"
        return {"id": req.get("id"), "result": "done"}

    a._dispatch_inner = dispatch_inner
    task = asyncio.create_task(a.serve(paths.socket_path()))
    try:
        assert await wait_for(lambda: paths.socket_path().exists(), timeout=5.0, step=0.05)
        yield a, gate, seen
    finally:
        gate.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        kill_private_server(tmux)


async def call_and_go(method: str) -> None:
    """A client that asks and closes its connection before the reply."""
    _, w = await asyncio.open_unix_connection(str(paths.socket_path()))
    w.write((json.dumps({"id": 1, "method": method}) + "\n").encode())
    await w.drain()
    await asyncio.sleep(0.1)
    w.close()
    await w.wait_closed()


async def test_a_read_whose_client_has_gone_is_cancelled_and_its_connection_freed(tmp_path, monkeypatch):
    async with agent_with_a_parking_call(tmp_path, monkeypatch) as (a, _gate, seen):
        await call_and_go("disk")
        assert await wait_for(lambda: seen.get("disk") == "cancelled", timeout=5.0, step=0.05)
        assert await wait_for(lambda: not a._conns, timeout=5.0, step=0.05)


async def test_an_act_whose_client_has_gone_runs_on_with_its_connection_freed(tmp_path, monkeypatch):
    async with agent_with_a_parking_call(tmp_path, monkeypatch) as (a, gate, seen):
        await call_and_go("kill")
        assert await wait_for(lambda: not a._conns, timeout=5.0, step=0.05)
        assert seen["kill"] == "started"  # not cut off part done
        held = [t for t in a._bg if not t.done()]
        assert held, "the act is held while it runs on"
        gate.set()
        assert await wait_for(lambda: seen.get("kill") == "ended", timeout=5.0, step=0.05)
        assert await wait_for(lambda: not any(t in a._bg for t in held), timeout=5.0, step=0.05)


async def test_a_half_closed_client_is_still_answered(tmp_path, monkeypatch):
    """`shiftlead-agent rpc` shuts its writing side once its stdin ends, and reads the replies still to come."""
    async with agent_with_a_parking_call(tmp_path, monkeypatch) as (a, gate, seen):
        r, w = await asyncio.open_unix_connection(str(paths.socket_path()))
        w.write(b'{"id": 7, "method": "disk"}\n')
        await w.drain()
        w.write_eof()
        await asyncio.sleep(0.5)  # ten looks at the connection
        assert seen["disk"] == "started" and a._conns
        gate.set()
        line = await asyncio.wait_for(r.readline(), 5)
        assert json.loads(line) == {"id": 7, "result": "done"}
        w.close()


async def test_a_call_still_pending_past_the_bound_is_logged_with_what_it_awaits(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr("sessionorc.agent_common.DISPATCH_SLOW", 0.2)
    caplog.set_level(logging.INFO, logger="shiftlead.agent")
    async with agent_with_a_parking_call(tmp_path, monkeypatch) as (_a, gate, _seen):
        r, w = await asyncio.open_unix_connection(str(paths.socket_path()))
        w.write(b'{"id": 3, "method": "kill"}\n')
        await w.drain()
        assert await wait_for(lambda: "pending" in caplog.text, timeout=5.0, step=0.05)
        gate.set()
        assert json.loads(await asyncio.wait_for(r.readline(), 5))["result"] == "done"
        w.close()
    pending = [r.getMessage() for r in caplog.records if "pending" in r.getMessage()]
    assert len(pending) == 1  # once, not once a look
    assert pending[0].startswith("rpc kill from None") and "parked_on_purpose" in pending[0]
    assert "awaiting: ServeMixin._dispatch (agent_serve.py:" in pending[0]  # from the call down
    assert any("rpc kill from None answered after" in r.getMessage() for r in caplog.records)


async def test_a_quick_call_is_answered_as_before(tmp_path, monkeypatch):
    async with agent_with_a_parking_call(tmp_path, monkeypatch) as (a, _gate, _seen):
        r, w = await asyncio.open_unix_connection(str(paths.socket_path()))
        for i in (1, 2):  # two calls on one connection, each answered in turn
            w.write((json.dumps({"id": i, "method": "paths"}) + "\n").encode())
            await w.drain()
            assert json.loads(await asyncio.wait_for(r.readline(), 5))["id"] == i
        w.close()
        assert await wait_for(lambda: not a._conns, timeout=5.0, step=0.05)
