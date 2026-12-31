"""TD-617 (design §4.4 *Per-session views*): the events stream's one subscriber — started by the first
page's stream, stopped by the last one's going, each event handed to `step` once, and a run that fails
ending every stream it holds so each page reconnects to a run of its own."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from conftest import wait_for

from shiftlead.ui import fanout as fan_mod
from shiftlead.ui.fanout import FAILED, Fanout, Stream

pytestmark = pytest.mark.unit


class Sock:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(json.loads(text))


class Client:
    def __init__(self, events: asyncio.Queue, opened: list[int]) -> None:
        self.events = events
        opened.append(1)

    async def __aenter__(self) -> Client:
        return self

    async def __aexit__(self, *a: Any) -> bool:
        return False

    async def subscribe(self, omit=None, answered=None):
        if answered:
            answered()
        while (ev := await self.events.get()) is not None:
            if isinstance(ev, BaseException):
                raise ev
            yield ev


def events_of(ws: Sock) -> list[dict[str, Any]]:
    """What a stream was sent but the groups, which a join marks (§4.5 *The Sessions page's own time*, TD-4743)."""
    return [m for m in ws.sent if m.get("event") != "groups"]


def hub() -> tuple[Fanout, asyncio.Queue, list[int], list[dict[str, Any]]]:
    events: asyncio.Queue = asyncio.Queue()
    opened: list[int] = []
    stepped: list[dict[str, Any]] = []

    async def seed() -> dict[str, Any]:
        return {}

    async def step(run, ev) -> None:
        stepped.append(ev)
        if ev.get("bad"):
            raise ValueError("this record does not draw")
        run.to_all(run.live, ev)

    async def regroup(state) -> dict[str, Any]:
        return {"groups": []}

    return Fanout(lambda: Client(events, opened), seed, step, regroup), events, opened, stepped


def joined(f: Fanout, n: int) -> list[tuple[Stream, Sock, asyncio.Task]]:
    out = []
    for _ in range(n):
        ws = Sock()
        s = Stream(ws)
        f.join(s)
        out.append((s, ws, asyncio.ensure_future(s.pump())))
    return out


async def test_every_stream_gets_each_event_from_one_step_and_the_last_leave_stops_the_run():
    f, events, opened, stepped = hub()
    pages = joined(f, 3)
    await events.put({"event": "doing", "n": 1})
    assert await wait_for(lambda: all(ws.sent for _, ws, _ in pages), timeout=2.0, step=0.01)
    assert opened == [1] and stepped == [{"event": "doing", "n": 1}]
    assert all(events_of(ws) == [{"event": "doing", "n": 1}] for _, ws, _ in pages)
    run = f.run
    assert run in fan_mod._RUNS  # a live run is told when a reading moves
    for s, _, t in pages:
        f.leave(s)
        t.cancel()
    assert f.run is None
    assert await wait_for(lambda: run.task.done(), timeout=2.0, step=0.01)
    # an ended run is told nothing more and is not kept, with its records, for the life of the process (TD-2851)
    assert run not in fan_mod._RUNS
    joined(f, 1)  # a page after the last left: a run of its own
    assert await wait_for(lambda: opened == [1, 1], timeout=2.0, step=0.01)


async def test_a_failed_run_ends_every_stream_saying_so_and_a_lost_agent_ends_them_quietly():
    f, events, _, _ = hub()
    pages = joined(f, 2)
    run = f.run
    await events.put(RuntimeError("boom"))
    assert await wait_for(lambda: all(t.done() for _, _, t in pages), timeout=2.0, step=0.01)
    assert all(ws.sent == [{"event": "error", "text": FAILED}] for _, ws, _ in pages)
    assert f.run is None and run not in fan_mod._RUNS  # a failed run is not kept either (TD-2851)
    pages = joined(f, 1)
    await events.put(ConnectionError("gone"))
    assert await wait_for(lambda: pages[0][2].done(), timeout=2.0, step=0.01)
    assert pages[0][1].sent == []


async def test_an_event_that_fails_to_draw_is_skipped_and_every_stream_goes_on():
    f, events, _, _ = hub()
    pages = joined(f, 2)
    await events.put({"event": "session", "bad": True})
    await events.put({"event": "doing", "n": 2})
    assert await wait_for(lambda: all(ws.sent for _, ws, _ in pages), timeout=2.0, step=0.01)
    assert all(events_of(ws) == [{"event": "doing", "n": 2}] for _, ws, _ in pages)
    assert not any(t.done() for _, _, t in pages) and f.run is not None
    for s, _, t in pages:
        f.leave(s)
        t.cancel()


async def test_a_page_too_far_behind_is_ended_to_reconnect(monkeypatch):
    monkeypatch.setattr(fan_mod, "QUEUE_MAX", 3)
    s = Stream(Sock())
    for i in range(5):
        s.put(json.dumps({"n": i}))
    await asyncio.wait_for(s.pump(), 2.0)  # ends by itself: the fourth put ended it
    assert [e["n"] for e in s.ws.sent] == [0, 1, 2]


# -- TD-2500: the run keeps up with the agent whatever its pace (§4.4 *Per-session views*) ---------------------


def drain(w: fan_mod.Folded) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        out = []
        while (ev := await w.get()) is not None:
            out.append(ev)
        return out

    return asyncio.run(go())


def test_a_burst_is_folded_to_each_records_newest_in_the_place_of_its_first():
    w = fan_mod.Folded()
    for ev in (
        {"event": "session", "session": {"id": "a", "n": 1}},
        {"event": "session", "session": {"id": "b", "n": 1}},
        {"event": "doing", "team": "t", "entry": {"n": 1}},
        {"event": "session", "session": {"id": "a", "n": 2}},
        {"event": "doing", "team": "t", "entry": {"n": 2}},
        {"event": "gone", "id": "b"},  # a record's `gone` replaces its delta: the newest says what it is
        {"event": "repos", "root": "/r", "repo": {"n": 1}},
        {"event": "repos", "root": "/r", "repo": {"n": 2}},
        {"event": "usage", "profile": "p"},
        {"event": "queue"},
        {"event": "queue"},
    ):
        w.put(ev)
    w.close()
    assert drain(w) == [
        {"event": "session", "session": {"id": "a", "n": 2}},  # a newer event takes the older's place
        {"event": "gone", "id": "b"},
        {"event": "doing", "team": "t", "entry": {"n": 1}},  # each doing entry is its own: the log keeps both
        {"event": "doing", "team": "t", "entry": {"n": 2}},
        {"event": "repos", "root": "/r", "repo": {"n": 2}},
        {"event": "usage", "profile": "p"},
        {"event": "queue"},
    ]


def test_a_record_pushed_faster_than_the_steps_is_drawn_in_its_turn_under_a_backlog():
    """One record pushed every 30 ms and ten others every 300 ms, a step taking 50 ms (review of PR #5230): the
    busy record keeps its place while it waits, so it is drawn at least once in every pass over what waits."""
    w = fan_mod.Folded()
    drawn_at: dict[str, list[int]] = {}
    ms = 0
    for step in range(200):  # ten seconds of 50 ms steps
        for t in range(ms, ms + 50):
            if t % 30 == 0:
                w.put({"event": "session", "session": {"id": "hot"}})
            if t % 300 == 0:
                for i in range(10):
                    w.put({"event": "session", "session": {"id": f"o{i}"}})
        ms += 50
        if len(w):
            ev = asyncio.run(w.get())
            drawn_at.setdefault(ev["session"]["id"], []).append(step)
    hot = drawn_at["hot"]
    assert len(hot) >= 15, f"the busy record was drawn {len(hot)} times"
    assert max(b - a for a, b in zip(hot, hot[1:], strict=False)) <= 11, "it waited behind more than one pass"
    assert all(len(v) >= 15 for v in drawn_at.values()), drawn_at


async def test_a_slow_step_draws_the_newest_delta_not_every_one_it_fell_behind_on():
    events: asyncio.Queue = asyncio.Queue()
    stepped: list[int] = []

    async def seed() -> dict[str, Any]:
        return {}

    async def step(run, ev) -> None:
        stepped.append(ev["session"]["n"])
        await asyncio.sleep(0.3)  # a step held up by the agent
        run.to_all(run.live, ev)

    async def regroup(state) -> dict[str, Any]:
        return {"groups": []}

    f = Fanout(lambda: Client(events, []), seed, step, regroup)
    ((s, ws, t),) = joined(f, 1)
    await events.put({"event": "session", "session": {"id": "a", "n": 0}})
    assert await wait_for(lambda: stepped == [0], timeout=3.0, step=0.01)
    for n in range(1, 50):  # forty-nine pushes inside one step
        await events.put({"event": "session", "session": {"id": "a", "n": n}})
    assert await wait_for(lambda: stepped and stepped[-1] == 49, timeout=3.0, step=0.01)
    assert stepped == [0, 49], "the first, then the newest it fell behind on"
    f.leave(s)
    t.cancel()


async def test_a_reading_beside_the_events_run_serves_the_last_and_reads_one_at_a_time():
    reads: list[int] = []
    gate = asyncio.Event()
    holder: dict[str, Any] = {"v": 0}

    async def read() -> None:
        reads.append(1)
        await gate.wait()
        holder["v"] += 1

    # anywhere else, a due read is waited on
    gate.set()
    await fan_mod.refresh(holder, True, True, read)
    assert holder["v"] == 1 and len(reads) == 1
    gate.clear()

    async def in_run() -> None:
        run = a_run()
        fan_mod.STREAM.set(run)
        for _ in range(3):  # three steps while the read is out: none waits, one read
            await asyncio.wait_for(fan_mod.refresh(holder, True, True, read), 0.1)
            await asyncio.sleep(0)
        assert holder["v"] == 1 and len(reads) == 2
        assert holder["_reading"] in run._beside, "held to the run's end"
        gate.set()
        await holder["_reading"]
        assert holder["v"] == 2
        await fan_mod.refresh(holder, False, True, read)  # not due: nothing read
        assert len(reads) == 2

    await asyncio.ensure_future(in_run())
    assert fan_mod.STREAM.get() is None, "the run's task alone draws from the last"


async def test_a_cold_reading_is_waited_on_even_in_the_events_run():
    holder: dict[str, Any] = {}

    async def read() -> None:
        await asyncio.sleep(0.05)
        holder["v"] = 1

    async def in_run() -> None:
        fan_mod.STREAM.set(a_run())
        await fan_mod.refresh(holder, True, False, read)
        assert holder["v"] == 1

    await asyncio.ensure_future(in_run())


def a_run() -> fan_mod.Run:
    async def nothing(*a: Any) -> dict[str, Any]:
        return {}

    return fan_mod.Run(lambda: None, nothing, nothing, nothing)


async def test_a_read_that_moves_a_reading_tells_every_live_run_what_to_redraw(monkeypatch):
    run = a_run()
    monkeypatch.setattr(fan_mod, "_RUNS", {run})
    holder: dict[str, Any] = {"v": None}
    nxt: list[dict[str, Any]] = [{"a": 1}, {"a": 1}, {"a": 2, "b": 1}]

    async def read() -> None:
        holder["v"] = nxt.pop(0)

    def moved(was: dict[str, Any], now: dict[str, Any]) -> set[str]:
        return {k for k in {*was, *now} if was.get(k) != now.get(k)}

    async def due() -> None:
        await fan_mod.refresh(holder, True, holder["v"] is not None, read, value=lambda: holder["v"], moved=moved)

    await due()  # the first reading: nothing was drawn from it
    await due()  # the same again
    assert not run.dirty.is_set() and not len(run.waiting)
    await due()  # moved: the records whose part moved are redrawn, and the groups marked
    assert run.dirty.is_set()
    run.waiting.close()
    # one step a record, so a redraw of many never holds the lock for all of them
    assert await run.waiting.get() == {"event": "redraw", "ids": ["a"]}
    assert await run.waiting.get() == {"event": "redraw", "ids": ["b"]}

    run2 = a_run()
    monkeypatch.setattr(fan_mod, "_RUNS", {run2})
    holder["v"], nxt[:] = {"x": 1}, [{"x": 2}]
    await fan_mod.refresh(holder, True, True, read, value=lambda: holder["v"])  # the headers alone draw it
    assert run2.dirty.is_set() and not len(run2.waiting)


async def test_work_beside_the_steps_is_logged_when_it_fails_and_ends_with_the_run(caplog):
    f, events, _, _ = hub()
    started = asyncio.Event()

    async def long() -> None:
        started.set()
        await asyncio.sleep(60)

    async def fails() -> None:
        raise ValueError("the usage reading does not draw")

    ((s, ws, t),) = joined(f, 1)
    run = f.run
    assert await wait_for(lambda: run.state is not None, timeout=3.0, step=0.01)
    run.soon("long", long, 0)
    run.soon("long", long, 0)  # one at a time per key
    run.soon("usage", fails, 0)
    await asyncio.wait_for(started.wait(), 2.0)
    (held,) = [t for t in run._beside if not t.done()]
    assert await wait_for(lambda: "an event could not be drawn: usage" in caplog.text, timeout=3.0, step=0.01)
    f.leave(s)  # the last page goes: the run ends, and what it ran beside it with it
    assert await wait_for(lambda: held.done(), timeout=3.0, step=0.01)
    assert held.cancelled()
    t.cancel()


async def test_a_backlog_of_steps_yields_the_loop_between_them():
    """A step that awaits only cached readings never yields, nor does a `get` with events waiting: the run yields
    between steps, so a redraw of every record, or any backlog, never holds the UI's loop for the whole of it, the
    terminals among it (review of PR #5230)."""
    f, events, _, stepped = hub()
    ((s, _, t),) = joined(f, 1)
    run = f.run
    assert await wait_for(lambda: run.state is not None, timeout=3.0, step=0.01)
    ticks: list[int] = []
    for n in range(200):
        run.waiting.put({"event": "doing", "n": n})  # a backlog, each its own

    async def ticker() -> None:
        while len(stepped) < 200:
            ticks.append(len(stepped))
            await asyncio.sleep(0)

    await asyncio.wait_for(ticker(), 5.0)
    assert len(set(ticks)) > 100, "the loop ran nothing else while the backlog was stepped"
    f.leave(s)
    t.cancel()


async def test_a_redraw_of_every_record_is_one_step_a_record_and_folds():
    """`reading_moved(None)` waits as one redraw of every record; a record's own redraw folds with the next of the
    same record, so a reading that moves twice before its step draws each record once."""
    run = a_run()
    run.reading_moved(None)
    run.reading_moved(None)
    run.reading_moved({"a"})
    run.reading_moved({"a", "b"})
    run.waiting.close()
    got = []
    while (ev := await run.waiting.get()) is not None:
        got.append(ev)
    assert got == [
        {"event": "redraw", "ids": None},
        {"event": "redraw", "ids": ["a"]},
        {"event": "redraw", "ids": ["b"]},
    ]


async def test_a_settings_read_anywhere_that_moves_them_redraws_every_record(monkeypatch):
    """The settings are read by more than the run — a page's request, the team save, the Settings page: any read
    that changes what was last read tells every live run to redraw every record, and one that changes nothing, or
    the first, tells none (review of PR #5230)."""
    from shiftlead.ui import uiconf

    run = a_run()
    monkeypatch.setattr(fan_mod, "_RUNS", {run})
    monkeypatch.setattr(uiconf, "_had", False)
    monkeypatch.setattr(uiconf, "_read", {"person": {}, "migrate": [], "teams": {}, "switched": {}})
    uiconf.set_read({"teams": {}})  # the first: nothing was drawn from one
    uiconf.set_read({"teams": {}})  # the same
    uiconf.set_read(None)  # the agent down keeps the last
    assert not run.dirty.is_set() and not len(run.waiting)
    uiconf.set_read({"teams": {"grind": {"until": "2099-01-01T00:00:00Z"}}})
    assert run.dirty.is_set()
    run.waiting.close()
    assert await run.waiting.get() == {"event": "redraw", "ids": None}
