"""TD-2507, TD-3071, TD-2634: an event loop that misses its beat has every thread's stack written once, by a thread of
the watch's own under the interpreter's lock; nothing is written for one that keeps it or once it has ended, nothing
in `src/` arms the C library's timer, and the host agent and the web UI each serve watched."""

from __future__ import annotations

import asyncio
import pathlib
import time

import pytest

from sessionorc import stall

pytestmark = pytest.mark.unit

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"


@pytest.fixture
def out(tmp_path, monkeypatch):
    """The stacks go to a file in place of stderr, late after 0.3 s."""
    f = (tmp_path / "err").open("w+")
    monkeypatch.setattr(stall, "LATE", 0.3)
    monkeypatch.setattr(stall, "BEAT", 0.05)
    monkeypatch.setattr(stall.sys, "__stderr__", f)
    yield lambda: (f.flush(), (tmp_path / "err").read_text())[1]
    f.close()


@pytest.fixture
def watches(monkeypatch):
    """Every `Watch` a `watched` makes."""
    made: list[stall.Watch] = []

    class Kept(stall.Watch):
        def __init__(self):
            super().__init__()
            made.append(self)

    monkeypatch.setattr(stall, "Watch", Kept)
    return made


def blocks_the_loop():
    time.sleep(1)


def test_a_loop_that_stops_answering_has_its_stack_written_once(out):
    async def serving():
        await asyncio.sleep(0.1)
        blocks_the_loop()
        return "done"

    assert asyncio.run(stall.watched(serving())) == "done"
    text = out()
    assert "blocks_the_loop" in text
    assert text.count("Stall: the event loop has not beaten") == 1, "one stall, one write, however long it lasts"
    assert "stall-watch" not in text, "the watch's own thread is left out"


def test_a_second_stall_after_a_beat_is_written_again(out):
    async def serving():
        await asyncio.sleep(0.1)
        blocks_the_loop()
        await asyncio.sleep(0.3)  # the loop beats between the two stalls
        blocks_the_loop()

    asyncio.run(stall.watched(serving()))
    assert out().count("Stall: the event loop has not beaten") == 2


def test_a_loop_that_keeps_its_beat_writes_nothing(out):
    async def serving():
        await asyncio.sleep(1.5)  # five times LATE, beaten every BEAT

    asyncio.run(stall.watched(serving()))
    assert out() == ""


def test_the_thread_ends_once_the_serving_ends_or_fails(out, watches):
    async def fails():
        await asyncio.sleep(0.1)
        raise RuntimeError("serve failed")

    async def serves():
        await asyncio.sleep(0.1)
        return "done"

    with pytest.raises(RuntimeError):
        asyncio.run(stall.watched(fails()))
    assert asyncio.run(stall.watched(serves())) == "done"
    assert len(watches) == 2
    assert not any(w.alive for w in watches), "each watch's thread has ended"


def test_a_late_beat_says_how_late(out, monkeypatch, caplog):
    monkeypatch.setattr(stall, "SLOW", 0.2)

    async def serving():
        await asyncio.sleep(0.1)
        blocks_the_loop()
        await asyncio.sleep(0.2)

    asyncio.run(stall.watched(serving()))
    assert any("the event loop was" in r.message for r in caplog.records)


def test_a_thread_that_will_not_start_ends_the_watch_and_never_the_serving(out, monkeypatch, caplog):
    def no_thread(_self):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(stall.Watch, "start", no_thread)

    async def serving():
        await asyncio.sleep(0.3)
        return "done"

    assert asyncio.run(stall.watched(serving())) == "done"
    assert any("could not be armed" in r.message for r in caplog.records)


def test_nothing_in_src_arms_the_c_librarys_timer():
    """TD-3071: `faulthandler.dump_traceback_later` wrote the stacks from outside the interpreter and crashed the UI."""
    hits = [str(p) for p in SRC.rglob("*.py") if "dump_traceback_later(" in p.read_text()]
    assert hits == []


def test_the_agents_service_serves_watched(watches, monkeypatch):
    """TD-2634: `agent.main(["serve"])` serves with its loop watched; taking the watch out fails here."""
    from sessionorc import agent

    monkeypatch.setattr(stall.sys, "setswitchinterval", lambda _s: None)  # `gil.share` leaves this interpreter
    seen: list[bool] = []

    async def serve(_agent, sock=None):
        seen.append(len(watches) == 1 and watches[0].alive)

    monkeypatch.setattr(agent, "serve_until_signal", serve)
    assert agent.main(["serve"]) == 0
    assert seen == [True], "the agent's loop is watched while it serves"
    assert not watches[0].alive, "and the watch ends with it"


def test_the_uis_service_serves_watched(watches, monkeypatch):
    """TD-2634: the web UI's `main` serves with its loop watched; taking the watch out fails here."""
    from shiftlead.ui import app, listener

    monkeypatch.setattr(stall.sys, "setswitchinterval", lambda _s: None)  # `gil.share` leaves this interpreter
    seen: list[bool] = []

    async def serve(*_a, **_k):
        seen.append(len(watches) == 1 and watches[0].alive)

    monkeypatch.setattr(listener, "serve", serve)
    assert app.main([]) == 0
    assert seen == [True], "the UI's loop is watched while it serves"
    assert not watches[0].alive, "and the watch ends with it"
