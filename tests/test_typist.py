"""A prompt is typed in one hand-off to a thread (design §4.2 *The typing is one hand-off to a thread*, TD-4790), on a
composer adapter over the fixture's private tmux server."""

from __future__ import annotations

import asyncio
import threading
import time

from conftest import park_ticks

from sessionorc import adapters
from sessionorc.client import LocalClient


async def _composer(agent, tmp_path) -> str:
    async with LocalClient() as c:
        (tmp_path / "w").mkdir()
        sid = (await c.call("create", name="w", dir=str(tmp_path / "w"), adapter="composer0"))["id"]

    async def painted() -> bool:
        return any(t.startswith(">>") for t in await agent.rpc_tail(sid, 3))

    assert await agent._poll(painted, 30), "the composer child never painted its prompt"
    await park_ticks(agent)
    return sid


def _submitted(agent, sid: str) -> list[str]:
    return [t for t in agent.tmux.capture_tail(sid, 20) if t.startswith("SUBMITTED ")]


def _rows_show(agent, sid: str, row: str, seconds: float) -> bool:
    """Whether the pane shows `row` within `seconds`, looked for without returning to the loop."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if row in agent.tmux.capture_tail(sid, 20):
            return True
        time.sleep(0.05)
    return False


async def test_a_typed_prompt_is_one_hand_off(agent, composerstubs, tmp_path, monkeypatch, caplog):
    """The loop is met to begin the typing and to end it: one call into a worker thread, `to_thread`'s and the
    typing pool's together, with the paste seen in the composer and the composer read empty."""
    sid = await _composer(agent, tmp_path)
    handed: list[str] = []
    loop = asyncio.get_running_loop()
    real = loop.run_in_executor
    monkeypatch.setattr(loop, "run_in_executor", lambda ex, fn, *a: handed.append(fn) or real(ex, fn, *a))
    await agent._type(sid, adapters.get("composer0"), "one go")
    assert len(handed) == 1
    assert _submitted(agent, sid) == ["SUBMITTED one go"]
    assert "did not show" not in caplog.text and "still shows" not in caplog.text


async def test_the_prompt_is_submitted_while_the_loop_is_held(agent, composerstubs, tmp_path):
    """A test's own blocking call holds the loop right after the hand-off: the prompt is in before it lets go."""
    sid = await _composer(agent, tmp_path)
    typing = asyncio.create_task(agent._submit(sid, adapters.get("composer0"), "while held"))
    await asyncio.sleep(0)  # the task hands the typing to its thread
    assert _rows_show(agent, sid, "SUBMITTED while held", 20), "nothing was submitted while the loop was held"
    await typing


async def test_a_cancel_holds_the_lock_until_the_thread_has_ended(agent, composerstubs, tmp_path, monkeypatch):
    """A cancelled call does not let go of the pane: the prompt is typed to its end, and the next lands whole."""
    sid = await _composer(agent, tmp_path)
    adapter = adapters.get("composer0")
    pasted, go = threading.Event(), threading.Event()
    send_key = agent.tmux.send_key

    def held(name, key):
        pasted.set()
        assert go.wait(20)
        send_key(name, key)

    monkeypatch.setattr(agent.tmux, "send_key", held)
    first = asyncio.create_task(agent._submit(sid, adapter, "first prompt"))
    assert await asyncio.to_thread(pasted.wait, 20), "the paste never reached its Enter"
    for _ in range(2):  # a second cancel is held back as the first is
        first.cancel()
        await asyncio.sleep(0.05)
        assert not first.done() and agent._typing[sid].locked()
    second = asyncio.create_task(agent._submit(sid, adapter, "second prompt"))
    await asyncio.sleep(0.1)
    go.set()
    try:
        await first
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("the cancel was lost")
    await second
    assert _submitted(agent, sid) == ["SUBMITTED first prompt", "SUBMITTED second prompt"]
