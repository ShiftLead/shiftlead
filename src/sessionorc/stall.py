"""What an event loop that stops answering was doing (TD-2507, TD-3071): while it runs, the loop stamps the time at
each beat, and a daemon thread of the watch's own reads the stamp. Where it is `LATE` seconds old, the thread writes
every thread's stack once to stderr, the service's journal, whatever holds the interpreter, and again only once the loop
has beaten since. The stacks are read from inside the interpreter (`sys._current_frames`), under its lock, so no frame
is read while it changes: the C library's timer (`faulthandler.dump_traceback_later`) that did this before wrote them
from outside it while the threads ran, and crashed the UI (TD-3071). A loop stuck in C code that holds the lock gets no
stacks. Nothing else is changed."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
import threading
import time
import traceback
from collections.abc import Coroutine
from typing import Any

log = logging.getLogger("shiftlead.stall")

BEAT = 0.5  # seconds between two beats, and between two reads of the stamp
LATE = 5.0  # seconds without a beat before the stacks are written
SLOW = 1.0  # seconds late at which a beat is logged


def stacks(late: float, skip: int | None = None) -> str:
    """Every thread's stack but `skip`'s, most recent call last, under a line that says how late the loop is."""
    names = {t.ident: t.name for t in threading.enumerate()}
    out = [f"Stall: the event loop has not beaten for {late:.1f} s; every thread's stack follows.\n"]
    for ident, frame in sys._current_frames().items():
        if ident == skip:
            continue
        out.append(f"\nThread {names.get(ident, '?')} ({ident:#x}), most recent call last:\n")
        out.extend(traceback.format_stack(frame))
    return "".join(out)


class Watch:
    """One loop's stamp, and the thread that reads it."""

    def __init__(self) -> None:
        self.last = time.monotonic()  # the loop's last beat; a float's assignment is atomic under the lock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def stamp(self) -> None:
        self.last = time.monotonic()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="stall-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(BEAT, 0.1) * 4)

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        written: float | None = None  # the stamp whose stall was written: once per stall
        while not self._stop.wait(BEAT):
            last = self.last
            late = time.monotonic() - last
            if late < LATE or written == last:
                continue
            written = last
            try:
                err = sys.__stderr__
                err.write(stacks(late, skip=threading.get_ident()))
                err.flush()
            except Exception:  # noqa: BLE001 — a stderr that will not take it: the watch goes on, the service too
                log.exception("the stall watch could not write the stacks")


async def beat(watch: Watch) -> None:
    """Stamp `watch` until cancelled, and log a beat that came `SLOW` seconds or more late, with how late: a loop kept
    busy by many short steps never goes `LATE` seconds without one."""
    loop = asyncio.get_running_loop()
    while True:
        watch.stamp()
        due = loop.time() + BEAT
        await asyncio.sleep(BEAT)
        if (late := loop.time() - due) >= SLOW:
            log.warning("the event loop was %.1f s late", late)


async def watched(serving: Coroutine[Any, Any, Any]) -> Any:
    """`serving` run with its loop watched; the watch's thread ends once it ends, however it does. A thread that will
    not start leaves the loop unwatched, logged, and never ends the service."""
    watch = Watch()
    try:
        watch.start()
    except Exception:  # noqa: BLE001 — no thread: the service runs on unwatched
        log.exception("the stall watch could not be armed: it is off")
    task = asyncio.create_task(beat(watch))
    try:
        return await serving
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):  # the watch never replaces the serving's own end
            await task
        watch.stop()
