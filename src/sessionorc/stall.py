"""What an event loop that stops answering was doing (TD-2507): while it runs, the loop re-arms a timer that the C
library keeps outside the interpreter (`faulthandler`). A loop that misses its beat for `LATE` seconds lets the timer
fire, which writes every thread's stack to stderr, the service's journal, whatever holds the interpreter. Nothing else
is changed."""

from __future__ import annotations

import asyncio
import contextlib
import faulthandler
import sys
from collections.abc import Coroutine
from typing import Any

BEAT = 0.5  # seconds between two re-arms
LATE = 5.0  # seconds without one before the stacks are written


async def beat() -> None:
    """Re-arm the timer until cancelled."""
    while True:
        faulthandler.dump_traceback_later(LATE, exit=False, file=sys.__stderr__)
        await asyncio.sleep(BEAT)


async def watched(serving: Coroutine[Any, Any, Any]) -> Any:
    """`serving` run with its loop watched; the timer is off once it ends, however it does."""
    task = asyncio.create_task(beat())
    try:
        return await serving
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        faulthandler.cancel_dump_traceback_later()
