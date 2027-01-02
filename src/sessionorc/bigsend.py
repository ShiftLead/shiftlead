"""A large answer is sent by a thread, not by the loop (design §4.4, TD-4971). The socket takes about 200 KB at
once and the loop sends the rest a piece each time it comes round, so an answer of some MB waits behind each of the
loop's holds in turn. A thread of this module's own pool writes it instead, on a duplicate of the connection's
socket, which does not block: it waits for it to be writable, then sends."""

from __future__ import annotations

import asyncio
import logging
import select
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sessionorc import agent_common

log = logging.getLogger("shiftlead.agent")

THREADS = 8  # its own, so a slow client holds none that the home's other work needs
TICK = 0.2  # seconds a thread waits on its socket before it looks for the agent's stop again


async def _flushed(writer: asyncio.StreamWriter) -> None:
    """Until nothing written earlier on this connection is left in the transport: `drain` alone returns with up to
    the high-water mark unsent, which the thread's bytes would then overtake."""
    transport = writer.transport
    if not transport.get_write_buffer_size():
        return
    transport.set_write_buffer_limits(0)
    try:
        await writer.drain()
    finally:
        transport.set_write_buffer_limits()  # asyncio's defaults, which the connection was made with


def _write(sock: socket.socket, data: bytes, method: str, gone: threading.Event, stop: threading.Event) -> bool:
    """On a thread: `data` on `sock`, whole (True), or False once the client has gone, has taken nothing for
    `LARGE_ANSWER_STALL`, or the send is given up (`gone`, `stop`). Closes `sock`, the duplicate, either way."""
    left = memoryview(data)
    try:
        writable = select.poll()
        writable.register(sock, select.POLLOUT)
        taken = time.monotonic()
        while left:
            if gone.is_set() or stop.is_set():
                return False
            try:
                left = left[sock.send(left) :]
                taken = time.monotonic()
            except BlockingIOError:
                if time.monotonic() - taken >= agent_common.LARGE_ANSWER_STALL:
                    log.warning(
                        "rpc %s: its client took nothing of a %d-byte answer for %.0fs; its connection is closed",
                        method,
                        len(data),
                        time.monotonic() - taken,
                    )
                    return False
                writable.poll(TICK * 1000)  # writable, hung up or in error: the next `send` says which
        return True
    except ConnectionError:
        return False  # the client went
    except OSError:
        log.exception("rpc %s: sending its %d-byte answer failed", method, len(data))
        return False
    finally:
        sock.close()


class BigSender:
    """The threads that send large answers. Every method is the loop's own to call."""

    def __init__(self) -> None:
        self.busy = 0  # threads sending now; one is counted until it ends, whoever stopped waiting for it
        self._pool: ThreadPoolExecutor | None = None  # made on first use
        self._stop = threading.Event()

    async def send(self, writer: asyncio.StreamWriter, data: bytes, method: str) -> bool | None:
        """`data` on `writer`'s connection from a thread: True once it is sent; False where the connection is to
        be closed (its client went or stopped taking, or the agent is stopping); None where no thread can take it,
        so the caller sends it from the loop: none free, no socket (an in-process test's writer), or the duplicate
        or the thread could not be had."""
        sock = writer.get_extra_info("socket")
        if sock is None or self._stop.is_set() or self.busy >= THREADS:
            return None
        try:
            async with asyncio.timeout(agent_common.LARGE_ANSWER_STALL):
                await _flushed(writer)
        except TimeoutError:
            log.warning("rpc %s: its client took nothing of the answers before it; its connection is closed", method)
            writer.transport.abort()  # a `close` would wait for what the client will not take
            return False
        if self.busy >= THREADS:  # taken while this one flushed; no await from here to the count
            return None
        try:
            dup = sock.dup()
        except OSError:
            log.exception("rpc %s: its socket could not be duplicated; the loop sends the answer", method)
            return None
        gone = threading.Event()
        try:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(THREADS, thread_name_prefix="answer")
            sent = asyncio.get_running_loop().run_in_executor(self._pool, _write, dup, data, method, gone, self._stop)
        except RuntimeError:  # no new thread to be had
            dup.close()
            log.exception("rpc %s: no thread started; the loop sends the answer", method)
            return None
        self.busy += 1
        sent.add_done_callback(self._freed)
        try:
            return await asyncio.shield(sent)  # a cancel must not mark the thread free while it still runs
        except asyncio.CancelledError:
            gone.set()
            raise

    def _freed(self, _sent: asyncio.Future[bool]) -> None:
        self.busy -= 1

    def stop(self) -> None:
        """The host agent's stop: each thread ends within `TICK`, and no send starts after it."""
        self._stop.set()
        if self._pool is not None:
            self._pool.shutdown(wait=False)
