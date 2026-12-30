"""TD-4640, design §4.4 *What a build costs*, *The bound, and how it is read*: the `queue` section tells the most
processor seconds one pass took beside its longest by the clock, so a pass the process was held during (swap, load, a
wait for the interpreter) is told from one whose own work was long."""

from __future__ import annotations

import asyncio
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


def test_computing_is_the_most_one_pass_computed_over_all_its_steps(spent):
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
    assert "queue 1.6 s (1.6%, longest 1.50 s, computing at most 0.04 s, ×2)" in stall.words(s.view())
