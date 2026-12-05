"""The host agent's memory: what the C library keeps once Python has let it go, given back, and what Python holds,
read on demand (design §4.4 *The agent's own memory*, TD-2738).

The agent's loop hands its reads to a pool of worker threads, and glibc gives each thread that allocates an arena of
its own, grown in 64 MiB heaps. A tick's text — a file read, a command's output, a parse — is mostly thrown away once
used, but what a cache keeps of it stays scattered through the arena, and glibc gives back to the system only the free
space at an arena's top, so the arena's resident size climbs with every tick that reads in it. `malloc_trim(0)` gives
back every free page of every arena. Every `TRIM_EVERY` the agent calls it and logs its anon memory before and after,
so the journal reads, over a day, both what the trim gave back and whether what is left climbs.

What is left, Python's own live objects, is read by `SIGUSR2`: the first starts `tracemalloc`, and each one after it
writes a report into `<home>/heap/` of the allocation sites holding most and of those grown most since the last
report. Tracing costs memory and time while it is on, and it stays on until the agent restarts."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import ctypes.util
import logging
import signal
import tracemalloc
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger("shiftlead.heap")

TRIM_EVERY = 600.0  # seconds between two trims
TOP = 30  # allocation sites in each of a report's two lists
FRAMES = 1  # frames kept per traced allocation: the site, not its callers

_trim: Callable[[int], int] | None = None
_last: tracemalloc.Snapshot | None = None


def _malloc_trim() -> Callable[[int], int] | None:
    """glibc's `malloc_trim`, or None where the C library has none (musl, macOS)."""
    global _trim
    if _trim is None:
        try:
            fn = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6").malloc_trim
        except (OSError, AttributeError):
            return None
        fn.argtypes, fn.restype = [ctypes.c_size_t], ctypes.c_int
        _trim = fn
    return _trim


def anon_kib(status: Path = Path("/proc/self/status")) -> int | None:
    """This process's `RssAnon` in KiB, None where it cannot be read."""
    try:
        for line in status.read_text().splitlines():
            if line.startswith("RssAnon:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def trim() -> tuple[int | None, int | None] | None:
    """Give the C library's free pages back; `(before, after)` anon KiB, or None where there is no `malloc_trim`.
    The call releases the interpreter while it runs (ctypes does), so a worker thread may make it."""
    fn = _malloc_trim()
    if fn is None:
        return None
    before = anon_kib()
    fn(0)
    return before, anon_kib()


async def trim_loop(every: float = TRIM_EVERY) -> None:
    """Trim every `every` seconds until cancelled, each logged; a trim that raises is logged and the next runs."""
    if _malloc_trim() is None:
        log.info("heap: no malloc_trim in this C library: the agent's free memory is not given back")
        return
    while True:
        await asyncio.sleep(every)
        try:
            got = await asyncio.to_thread(trim)
        except Exception:  # noqa: BLE001 — a trim never ends the service
            log.exception("heap: malloc_trim failed")
            continue
        if got is not None:
            before, after = got
            log.info("heap: anon memory %s MiB, %s MiB after malloc_trim", _mib(before), _mib(after))


def _mib(kib: int | None) -> str:
    return "?" if kib is None else str(kib // 1024)


def report(into: Path | None = None) -> Path | None:
    """The `SIGUSR2` reading: start tracing where it is off (None, nothing written), else write a report and keep its
    snapshot for the next one's growth list. The report's path is logged and returned."""
    global _last
    if not tracemalloc.is_tracing():
        tracemalloc.start(FRAMES)
        _last = None
        log.info("heap: tracemalloc started; the next SIGUSR2 writes a report")
        return None
    snap = tracemalloc.take_snapshot().filter_traces(
        [tracemalloc.Filter(False, tracemalloc.__file__), tracemalloc.Filter(False, "<unknown>")]
    )
    current, peak = tracemalloc.get_traced_memory()
    lines = [
        f"at {datetime.now(UTC).isoformat(timespec='seconds')}",
        f"anon memory {_mib(anon_kib())} MiB; traced {current // 2**20} MiB, peak {peak // 2**20} MiB",
        "",
        f"holding most (top {TOP}):",
        *(f"  {s}" for s in snap.statistics("lineno")[:TOP]),
    ]
    if _last is not None:
        lines += ["", f"grown most since the last report (top {TOP}):"]
        lines += [f"  {s}" for s in snap.compare_to(_last, "lineno")[:TOP]]
    _last = snap
    folder = into or paths.home() / "heap"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"heap-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info("heap: report written to %s", out)
    return out


def _on_signal(loop: asyncio.AbstractEventLoop, pending: set[asyncio.Future[Any]]) -> None:
    fut = loop.run_in_executor(None, _report_logged)
    pending.add(fut)
    fut.add_done_callback(pending.discard)


def _report_logged() -> None:
    try:
        report()
    except Exception:  # noqa: BLE001 — a reading never ends the service
        log.exception("heap: the report could not be written")


async def kept(serving: Coroutine[Any, Any, Any], every: float = TRIM_EVERY) -> Any:
    """`serving` run with its memory trimmed every `every` seconds and read on `SIGUSR2`; both end with it."""
    loop = asyncio.get_running_loop()
    pending: set[asyncio.Future[Any]] = set()
    task = asyncio.create_task(trim_loop(every))
    handled = False
    with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):  # no signals here: no reading
        loop.add_signal_handler(signal.SIGUSR2, _on_signal, loop, pending)
        handled = True
    try:
        return await serving
    finally:
        if handled:
            loop.remove_signal_handler(signal.SIGUSR2)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):  # the trim never replaces the serving's own end
            await task
