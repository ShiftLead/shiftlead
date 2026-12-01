"""What an event loop that stops answering was doing (TD-2507): while it runs, the loop re-arms a timer that the C
library keeps outside the interpreter (`faulthandler`). A loop that misses its beat for `LATE` seconds lets the timer
fire, which writes every thread's stack to stderr, the service's journal, whatever holds the interpreter. Nothing else
is changed."""

from __future__ import annotations

import asyncio
import contextlib
import faulthandler
import logging
import sys
from collections.abc import Coroutine
from typing import Any

log = logging.getLogger("shiftlead.stall")

BEAT = 0.5  # seconds between two re-arms
LATE = 5.0  # seconds without one before the stacks are written
SLOW = 1.0  # seconds late at which a beat is logged


async def beat() -> None:
    """Re-arm the timer until cancelled, and log a beat that came `SLOW` seconds or more late, with how late: a loop
    kept busy by many short steps never lets the timer fire. A timer that will not arm ends the watch, logged, and never
    the service."""
    loop = asyncio.get_running_loop()
    while True:
        try:
            faulthandler.dump_traceback_later(LATE, exit=False, file=sys.__stderr__)
        except Exception:  # noqa: BLE001 — no thread, no descriptor: the service runs on unwatched
            log.exception("the stall watch could not be armed: it is off")
            return
        due = loop.time() + BEAT
        await asyncio.sleep(BEAT)
        if (late := loop.time() - due) >= SLOW:
            log.warning("the event loop was %.1f s late", late)


async def watched(serving: Coroutine[Any, Any, Any]) -> Any:
    """`serving` run with its loop watched; the timer is off once it ends, however it does."""
    task = asyncio.create_task(beat())
    try:
        return await serving
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):  # the watch never replaces the serving's own end
            await task
        faulthandler.cancel_dump_traceback_later()
