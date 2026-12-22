"""What a build of the rows costs, told from what it waits for (design §4.4 *What a build costs, and what is not kept*;
TD-3463): the build's own CPU time on the loop and on its worker threads, the garbage collections among it and each
part's time less its waits; the Sessions page's headers give way to a build under way; and the keepers of the rows
and the counts ask for a `repos` event without its facts."""

from __future__ import annotations

import asyncio
import gc
import time

import pytest
from test_ui_fanout import hub, joined
from test_ui_rows import _Home, _home_app, _never

from shiftlead.ui import rows, timing

pytestmark = [pytest.mark.unit, pytest.mark.keeps_rows]


def _spin(seconds: float) -> None:
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        pass


async def test_a_build_counts_its_own_cpu_on_the_loop_and_its_threads_and_leaves_out_its_waits_and_the_loops_others():
    """The loop's steps and the worker threads' calls are the build's; a sleep, a read's wait and what another task
    computes meanwhile are not, and the decoding of an answer is the read's, never the build's own work."""
    work: list[timing.Work] = []

    async def other() -> None:
        await asyncio.sleep(0.005)
        _spin(0.05)  # another task's work on the loop, while the build sleeps

    async def read() -> None:
        _spin(0.03)  # an answer decoded: the read's

    async def build() -> None:
        w = timing.work_begin()
        work.append(w)
        _spin(0.04)  # on the loop
        neighbour = asyncio.ensure_future(other())
        await asyncio.sleep(0.1)  # waiting
        await timing.Stepped(read(), w.decoded)
        with timing.part("threads"):
            await timing.off(_spin, 0.06)
            await asyncio.sleep(0.05)
        await neighbour

    async def stepped() -> None:
        await timing.Stepped(build(), lambda s: work[0].spent(s))

    async def run() -> None:
        await asyncio.get_running_loop().create_task(stepped())  # a context of its own, as the keeper's build

    await run()
    w = work[0]
    assert 0.03 * 1000 * 0.9 <= w.read <= 30 * 1.5
    assert 130 * 0.9 <= w.cpu <= 130 + 25, "40 on the loop, 60 on a thread and 30 decoded; none of the other's 50"
    assert 105 <= w.parts["threads"] <= 105 + 60  # its wall time: the thread's call and the sleep, no read in it
    assert timing.work_now() is None, "a build's figures are its own context's"


async def test_a_part_leaves_out_the_waits_for_the_host_agents_answers():
    work = timing.work_begin()
    with timing.part("board"):
        t0 = time.perf_counter()
        await asyncio.sleep(0.05)
        work.waited += (time.perf_counter() - t0) * 1000  # as `Readings.call` adds a read's wait
        _spin(0.02)
    assert 15 <= work.parts["board"] <= 45


async def test_a_collection_on_a_builds_thread_is_counted_to_it_and_one_elsewhere_is_not():
    work = timing.work_begin()
    await timing.off(gc.collect)
    assert work.gc > 0
    was = work.gc
    await asyncio.get_running_loop().run_in_executor(None, gc.collect)  # no build's context
    assert work.gc == was


async def test_a_cancel_reaches_the_stepped_coroutine_and_its_steps_are_counted():
    spent: list[float] = []
    got: list[str] = []

    async def build() -> None:
        try:
            _spin(0.01)
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            got.append("cancelled")
            raise

    task = asyncio.ensure_future(timing.Stepped(build(), spent.append))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert got == ["cancelled"] and sum(spent) >= 0.009


def test_outside_a_build_off_is_to_thread_and_part_times_nothing():
    async def run() -> object:
        with timing.part("x"):
            return await timing.off(lambda: 7)

    assert asyncio.run(run()) == 7 and timing.work_now() is None


async def test_clear_waits_for_a_build_under_way_and_no_longer_than_its_bound(monkeypatch):
    """The headers' redraw waits for a build of the rows under way (or asked for now), its bound at most, and not at
    all where no keeper runs."""
    monkeypatch.setattr(rows, "CLEAR_AFTER", 0.0)
    gate = asyncio.Event()

    async def build():
        await gate.wait()
        return {"board": ([], ""), "repos_n": {}}

    keeper = rows.RowsKeeper(build, client=_never)
    t0 = time.monotonic()
    await keeper.clear()  # not started: nothing to give way to
    assert time.monotonic() - t0 < 0.05
    keeper.start()
    try:
        await asyncio.sleep(0.02)
        assert keeper.busy
        t0 = time.monotonic()
        await keeper.clear(bound=0.1)  # a build that does not end: the bound
        assert 0.09 <= time.monotonic() - t0 < 0.5
        waiting = asyncio.ensure_future(keeper.clear(bound=5.0))
        await asyncio.sleep(0.05)
        assert not waiting.done()
        gate.set()
        await asyncio.wait_for(waiting, 2.0)
        assert not keeper.busy and keeper.builds == 1
    finally:
        await keeper.stop()


async def test_the_headers_flush_reads_the_groups_only_after_clear_and_never_under_its_wait(monkeypatch):
    """The groups' flush awaits `clear` before it takes the lock and reads the groups (TD-3463): a delta is drawn
    meanwhile, and the groups are read once `clear` answers."""
    from shiftlead.ui import fanout

    monkeypatch.setattr(fanout, "HEADS_EVERY", 0)
    f, events, _opened, stepped = hub()
    cleared = asyncio.Event()
    order: list[str] = []

    async def clear() -> None:
        order.append("clear")
        await cleared.wait()

    f._parts = (*f._parts[:5], clear)
    regroup = f._parts[3]

    async def regrouped(state):
        order.append("groups")
        return await regroup(state)

    f._parts = (*f._parts[:3], regrouped, *f._parts[4:])
    pages = joined(f, 1)
    page = pages[0][0]
    page.light = False  # a full page: its groups are flushed
    page.heads_key = "{}"
    f.run.dirty.set()
    await asyncio.sleep(0.05)
    await events.put({"event": "doing", "n": 1})
    await asyncio.sleep(0.05)
    assert stepped and order == ["clear"], "a delta is drawn while the flush waits, and no groups are read"
    cleared.set()
    for _ in range(100):
        if "groups" in order:
            break
        await asyncio.sleep(0.01)
    assert order[:2] == ["clear", "groups"]
    await events.put(None)
    for _s, _ws, t in pages:
        t.cancel()


def test_the_app_wires_the_flush_to_the_rows_keeper_and_the_keepers_to_the_asks_omit(tmp_path, monkeypatch):
    from shiftlead.ui import fanout

    ui = _home_app(monkeypatch, tmp_path, _Home(tmp_path))
    made: list[tuple] = []
    real = fanout.Fanout.__init__

    def init(self, *a, **k):
        made.append((a, k))
        real(self, *a, **k)

    monkeypatch.setattr(ui.Fanout, "__init__", init)
    ui.create_app()
    ((_a, k),) = made
    assert k["clear"].__self__.__class__ is rows.RowsKeeper and k["omit"] == ui.REPOS_OMIT_PAGE
    assert {"ledger", "completed", "prs", "boards"} <= set(ui.REPOS_OMIT_ASK)
