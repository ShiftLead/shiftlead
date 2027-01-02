"""TD-4640 and TD-4970, design §4.4 *What a build costs*, *The bound, and how it is read*: the `queue` section tells,
beside its longest pass by the clock, that pass's own processor seconds and how much of them was garbage collection, so
a pass the process was held during (swap, load, a wait for the interpreter) is told from one whose own work was long;
each pass of a second or more is logged; and the hour's full collections are told."""

from __future__ import annotations

import asyncio
import gc
import logging
import threading
import time

import pytest

from sessionorc import stall

pytestmark = pytest.mark.unit


@pytest.fixture
def spent(monkeypatch):
    s = stall.Spent()
    monkeypatch.setattr(stall, "spent", s)
    return s


def computes(seconds: float) -> None:
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        pass


def test_a_pass_held_without_computing_is_long_by_the_clock_alone(spent):
    async def held():
        time.sleep(0.3)  # the thread is not running, as when the process is swapped out or waits for the interpreter

    asyncio.run(stall.timed("queue", held()))
    queue = spent.view()["sections"]["queue"]
    assert queue["longest"] >= 0.3
    assert queue["computing"] < 0.1


def test_computing_is_a_passs_over_all_its_steps(spent):
    async def two_steps():
        computes(0.1)
        await asyncio.sleep(0)
        computes(0.1)

    async def short():
        pass

    async def passes():
        await stall.timed("queue", two_steps())
        await stall.timed("queue", short())

    asyncio.run(passes())
    queue = spent.view()["sections"]["queue"]
    assert queue["n"] == 2 and queue["computing"] >= 0.2


def test_the_longest_passs_figures_are_its_own_though_another_computed_more():
    s = stall.Spent()  # the seconds given, since a busy machine can make the computing pass the longer by the clock
    s.add("queue", 0.2, 0.2, 0.1)
    s.add("queue", 0.4, 0.01)
    s.add("queue", 0.3, 0.3, 0.2)
    queue = s.view()["sections"]["queue"]
    assert (queue["longest"], queue["computing"], queue["collecting"]) == (0.4, 0.01, 0.0)
    assert "longest 0.40 s, 0.01 s of it computing, 0.00 s of that collecting" in stall.words(s.view())


def test_the_longest_passs_figures_are_its_own_across_the_accounts_minutes():
    now = [0.0]
    s = stall.Spent(clock=lambda: now[0])
    s.add("queue", 1.5, 0.04, 0.01)
    now[0] = 100.0
    s.add("queue", 0.5, 0.4, 0.3)
    queue = s.view()["sections"]["queue"]
    assert (queue["longest"], queue["computing"], queue["collecting"]) == (1.5, 0.04, 0.01)


def test_each_pass_of_a_second_or_more_has_a_journal_line_of_its_own(spent, caplog):
    caplog.set_level(logging.WARNING, logger="shiftlead.stall")
    spent.add("queue", 1.02, 0.33, 0.21)
    spent.add("queue", 0.99, 0.5, 0.4)
    spent.add("queue", 1.0, 0.01)
    spent.add("tick", 5.0, 5.0)  # no section of COMPUTING
    assert [r.getMessage() for r in caplog.records] == [
        "the queue's pass held the loop 1.02 s, 0.33 s of it computing, 0.21 s of that collecting",
        "the queue's pass held the loop 1.00 s, 0.01 s of it computing, 0.00 s of that collecting",
    ]


def test_a_slow_pass_that_fails_is_logged_as_it_ends(spent, caplog, monkeypatch):
    monkeypatch.setattr(stall, "SLOW", 0.1)
    caplog.set_level(logging.WARNING, logger="shiftlead.stall")

    async def fails():
        time.sleep(0.2)
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        asyncio.run(stall.timed("queue", fails()))
    assert "the queue's pass held the loop 0.2" in caplog.text


def test_a_collection_in_a_pass_is_its_figure_and_every_full_one_is_the_hours(spent):
    class Slow:
        """Garbage whose collection computes, so the collection is long enough to read."""

        def __init__(self):
            self.me = self

        def __del__(self):
            computes(0.1)

    async def collects():
        Slow()
        gc.collect()

    async def serving():
        await stall.timed("queue", collects())
        other = threading.Thread(target=gc.collect)
        other.start()
        other.join()

    was = gc.isenabled()
    gc.disable()  # only the two asked for
    try:
        gc.collect()
        asyncio.run(stall.watched(serving()))
    finally:
        if was:
            gc.enable()
    view = spent.view()
    queue = view["sections"]["queue"]
    assert 0.1 <= queue["collecting"] <= queue["computing"] + 0.01
    assert view["collections"]["n"] == 2 and view["collections"]["longest"] >= 0.1
    assert f"collections ×2, longest {view['collections']['longest']:.2f} s" in stall.words(view)
    assert stall._collection not in gc.callbacks


def test_a_collection_in_a_section_inside_a_pass_is_that_sections(spent):
    async def inner():
        computes(0.05)
        stall._running.collected += 0.05  # as the callback adds it

    async def outer():
        await stall.timed("push · tick", inner())

    asyncio.run(stall.timed("queue", outer()))
    assert spent.view()["sections"]["queue"]["collecting"] == 0.0


def test_the_collections_of_over_an_hour_ago_are_dropped():
    now = [0.0]
    s = stall.Spent(clock=lambda: now[0])
    s.full_collection(0.42)
    now[0] = stall.WINDOW - 1
    assert s.view()["collections"] == {"n": 1, "longest": 0.42}
    now[0] = stall.WINDOW
    assert "collections" not in s.view() and "collections" not in stall.words(s.view())


def test_a_section_inside_a_pass_counts_its_own_computing(spent):
    async def inner():
        computes(0.2)

    async def outer():
        await stall.timed("push · tick", inner())

    asyncio.run(stall.timed("queue", outer()))
    sections = spent.view()["sections"]
    assert sections["queue"]["computing"] < 0.1
    assert "computing" not in sections["push · tick"], "told for the sections of COMPUTING alone"


def test_the_words_say_what_the_longest_pass_computed():
    now = [0.0]
    s = stall.Spent(clock=lambda: now[0])
    s.add("queue", 1.5, 0.04)
    s.add("queue", 0.1, 0.02)
    now[0] = 100.0
    said = "longest 1.50 s, 0.04 s of it computing, 0.00 s of that collecting, ×2)"
    assert f"queue 1.6 s (1.6%, {said}" in stall.words(s.view())
