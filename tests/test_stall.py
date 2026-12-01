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


def test_a_loop_that_keeps_its_beat_writes_nothing(out):
    async def serving():
        await asyncio.sleep(1)

    asyncio.run(stall.watched(serving()))
    assert out() == ""


def test_the_timer_is_off_once_the_serving_ends_or_fails(out):
    async def fails():
        await asyncio.sleep(0.1)
        raise RuntimeError("serve failed")

    with pytest.raises(RuntimeError):
        asyncio.run(stall.watched(fails()))
    time.sleep(0.6)
    assert out() == ""
