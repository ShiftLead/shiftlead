"""TD-2507: an event loop that misses its beat has every thread's stack written, and nothing is written for one that
keeps it or once it has ended."""

from __future__ import annotations

import asyncio
import faulthandler
import time

import pytest

from sessionorc import stall

pytestmark = pytest.mark.unit


@pytest.fixture
def out(tmp_path, monkeypatch):
    """The stacks go to a file in place of stderr, late after 0.3 s."""
    f = (tmp_path / "err").open("w+")
    monkeypatch.setattr(stall, "LATE", 0.3)
    monkeypatch.setattr(stall, "BEAT", 0.05)
    monkeypatch.setattr(stall.sys, "__stderr__", f)
    yield lambda: (f.flush(), (tmp_path / "err").read_text())[1]
    faulthandler.cancel_dump_traceback_later()
    f.close()


def blocks_the_loop():
    time.sleep(1)


def test_a_loop_that_stops_answering_has_its_stack_written(out):
    async def serving():
        await asyncio.sleep(0.1)
        blocks_the_loop()
        return "done"

    assert asyncio.run(stall.watched(serving())) == "done"
    assert "blocks_the_loop" in out()


def test_a_loop_that_keeps_its_beat_writes_nothing(out, monkeypatch):
    monkeypatch.setattr(stall, "LATE", 2.0)  # run past it, so a timer never re-armed would fire; a gap under 2 s is not

    async def serving():
        await asyncio.sleep(4)

    asyncio.run(stall.watched(serving()))
    assert out() == ""


def test_the_timer_is_off_once_the_serving_ends_or_fails(out, monkeypatch):
    off: list[int] = []
    real = faulthandler.cancel_dump_traceback_later
    monkeypatch.setattr(stall.faulthandler, "cancel_dump_traceback_later", lambda: (off.append(1), real()))

    async def fails():
        await asyncio.sleep(0.1)
        raise RuntimeError("serve failed")

    with pytest.raises(RuntimeError):
        asyncio.run(stall.watched(fails()))
    assert off, "the timer is cancelled on the way out"


def test_a_late_beat_says_how_late(out, monkeypatch, caplog):
    monkeypatch.setattr(stall, "SLOW", 0.2)

    async def serving():
        await asyncio.sleep(0.1)
        blocks_the_loop()
        await asyncio.sleep(0.2)

    asyncio.run(stall.watched(serving()))
    assert any("the event loop was" in r.message for r in caplog.records)


def test_a_timer_that_will_not_arm_ends_the_watch_and_never_the_serving(out, monkeypatch, caplog):
    def no_thread(*_a, **_k):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(stall.faulthandler, "dump_traceback_later", no_thread)

    async def serving():
        await asyncio.sleep(0.3)
        return "done"

    assert asyncio.run(stall.watched(serving())) == "done"
    assert any("could not be armed" in r.message for r in caplog.records)
