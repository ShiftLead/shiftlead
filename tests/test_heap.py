"""TD-2738: the host agent gives the C library's free memory back on a beat and logs it, and a SIGUSR2 starts
tracemalloc and then writes a report of what Python holds and what grew."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import tracemalloc

import pytest

from sessionorc import agent, heap

pytestmark = pytest.mark.unit


@pytest.fixture
def untraced():
    was = tracemalloc.is_tracing()
    heap._last = None
    yield
    if tracemalloc.is_tracing() and not was:
        tracemalloc.stop()
    heap._last = None


def test_a_trim_reads_anon_memory_before_and_after():
    got = heap.trim()
    assert got is not None, "glibc's malloc_trim is on this host"
    before, after = got
    assert before is not None and after is not None and before > 0 and after > 0


def test_anon_memory_unreadable_is_none(tmp_path):
    assert heap.anon_kib(tmp_path / "missing") is None
    (tmp_path / "status").write_text("Name:\tx\nRssAnon:\tlots kB\n")
    assert heap.anon_kib(tmp_path / "status") is None


def test_the_loop_trims_and_logs_each_trim(caplog, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(heap, "trim", lambda: (calls.append(1), (2048 * 1024, 512 * 1024))[1])

    async def serving():
        while len(calls) < 2:
            await asyncio.sleep(0.01)
        return "done"

    with caplog.at_level(logging.INFO, logger="shiftlead.heap"):
        assert asyncio.run(heap.kept(serving(), every=0.01)) == "done"
    assert "anon memory 2048 MiB, 512 MiB after malloc_trim" in caplog.text


def test_a_trim_that_raises_is_logged_and_the_loop_goes_on(caplog, monkeypatch):
    calls: list[int] = []

    def boom():
        calls.append(1)
        raise OSError("no")

    monkeypatch.setattr(heap, "trim", boom)

    async def serving():
        while len(calls) < 2:
            await asyncio.sleep(0.01)
        return "done"

    with caplog.at_level(logging.INFO, logger="shiftlead.heap"):
        assert asyncio.run(heap.kept(serving(), every=0.01)) == "done"
    assert "malloc_trim failed" in caplog.text


def test_with_no_malloc_trim_nothing_is_trimmed(caplog, monkeypatch):
    monkeypatch.setattr(heap, "_malloc_trim", lambda: None)
    assert heap.trim() is None

    async def serving():
        await asyncio.sleep(0.05)
        return "done"

    with caplog.at_level(logging.INFO, logger="shiftlead.heap"):
        assert asyncio.run(heap.kept(serving(), every=0.01)) == "done"
    assert "no malloc_trim" in caplog.text


held: list[bytes] = []


def test_the_first_reading_starts_tracing_and_the_next_write_reports(tmp_path, untraced):
    if tracemalloc.is_tracing():
        pytest.skip("tracemalloc already on")
    assert heap.report(tmp_path) is None and tracemalloc.is_tracing()
    first = heap.report(tmp_path)
    assert first is not None
    text = first.read_text()
    assert "anon memory" in text and "holding most" in text and "grown most" not in text
    held.extend(bytes(4096) for _ in range(2000))  # ~8 MiB, each block its own: a folded constant is one object
    try:
        second = heap.report(tmp_path)
        assert second is not None
        grown = second.read_text().split("grown most", 1)[1]
        assert "test_heap.py" in grown.splitlines()[1]
    finally:
        held.clear()


def test_sigusr2_reads_the_heap_while_serving(tmp_path, monkeypatch, untraced):
    got: list[int] = []
    monkeypatch.setattr(heap, "report", lambda into=None: got.append(1))

    async def serving():
        os.kill(os.getpid(), signal.SIGUSR2)
        while not got:
            await asyncio.sleep(0.01)
        return "done"

    assert asyncio.run(heap.kept(serving(), every=60)) == "done"
    assert got == [1]
    assert signal.getsignal(signal.SIGUSR2) == signal.SIG_DFL  # the handler goes with the serving


def test_the_agents_service_serves_under_the_trim(monkeypatch):
    seen: list[str] = []

    async def kept(serving, every=heap.TRIM_EVERY):
        seen.append("kept")
        return await serving

    async def serve(_agent, sock=None):
        assert seen == ["kept"]

    monkeypatch.setattr(heap, "kept", kept)
    monkeypatch.setattr(agent, "serve_until_signal", serve)
    monkeypatch.setattr(agent.gil, "share", lambda: None)
    assert agent.main(["serve"]) == 0 and seen == ["kept"]
