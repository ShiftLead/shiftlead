"""`ao focus` of a machine node's session (design §4.6 *`ao focus`*, *When the link drops*): the person's terminal in
raw mode, carried over the node's link through the home agent (`sessionorc.termclient`). The pane's bytes go to
stdout, each acked once written; stdin and a window change go to the node. The terminal's settings, and the screen
tmux drew on, are put back on
every way out, and a dropped link or a restarting home agent is waited out."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import termios
import time
import tty
from typing import NamedTuple

from sessionorc import termwire
from sessionorc.client import AgentError, AgentUnavailable
from sessionorc.termclient import TermClient

RETRY_EVERY = 2.0  # seconds between tries while a terminal that was open is waited for
SEEN_AFTER = 5.0  # input read sooner after an attach may be the terminal answering tmux's questions
SEEN_EVERY = 600.0  # `seen` is said at most this often

LOST_AGENT = "the host agent is not answering"

# What tmux turns on in the person's terminal and, ending by itself, turns off again. A terminal that ends any other way
# (lost, dead, or left from here) never gets tmux's own goodbye, so this is written instead: the alternate screen, the
# cursor, the mouse, bracketed paste, focus reports, application keys, the scroll region and the colours
RESTORE_SCREEN = (
    b"\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?2004l\x1b[?1004l\x1b[?1l\x1b>\x1b[r\x1b[0m\x1b[?25h\x1b[?1049l"
)


class Outcome(NamedTuple):
    """The exit code, and the error to say once the terminal is back to its normal mode."""

    code: int
    error: str | None = None


class _Focus:
    def __init__(self, address: str, caller: str | None, fd_in: int, fd_out: int):
        self.address, self.caller = address, caller
        self.fd_in, self.fd_out = fd_in, fd_out
        self.saved = termios.tcgetattr(fd_in)
        self.raw = False
        self.drawn = False  # this attach has written the pane's bytes, so tmux may have set modes on the screen
        self.resized = asyncio.Event()
        self.sized: tuple[int, int] = (0, 0)
        self.said_seen: float | None = None

    # -- the person's terminal --

    def size(self) -> tuple[int, int]:
        try:
            cols, rows = os.get_terminal_size(self.fd_out)
        except OSError:
            cols = rows = 0
        return (
            min(cols, termwire.GRID_MOST) if cols > 0 else 80,
            min(rows, termwire.GRID_MOST) if rows > 0 else 24,
        )

    def set_raw(self, *, discard: bool) -> None:
        """`discard`: throw away what was typed while nothing was attached."""
        self.raw, self.drawn = True, False
        if discard:
            termios.tcflush(self.fd_in, termios.TCIFLUSH)
        tty.setraw(self.fd_in, termios.TCSADRAIN)

    def set_normal(self, *, said_goodbye: bool = False) -> None:
        """The settings the terminal had, and, where the pane drew and tmux said no goodbye of its own, its modes on the
        screen undone too. Before a draw there is nothing to undo, and the restore would move the cursor."""
        if not self.raw:
            return
        self.raw = False
        if self.drawn and not said_goodbye:
            with contextlib.suppress(OSError):
                self.write(RESTORE_SCREEN)
        with contextlib.suppress(termios.error, OSError):
            termios.tcsetattr(self.fd_in, termios.TCSADRAIN, self.saved)

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            try:
                view = view[os.write(self.fd_out, view) :]
            except BlockingIOError:
                time.sleep(0.01)

    async def read(self) -> bytes:
        """What the person typed, empty when the terminal is gone."""
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[None] = loop.create_future()
        loop.add_reader(self.fd_in, lambda: ready.done() or ready.set_result(None))
        try:
            await ready
        finally:
            loop.remove_reader(self.fd_in)
        try:
            return os.read(self.fd_in, termwire.CUT)
        except OSError:
            return b""

    # -- one attach --

    async def open(self) -> TermClient:
        self.resized.clear()
        self.sized = self.size()
        return await TermClient.open(self.address, "tty", *self.sized, caller=self.caller)

    async def see(self, term: TermClient) -> None:
        now = time.monotonic()
        if self.said_seen is None or now - self.said_seen >= SEEN_EVERY:
            self.said_seen = now
            await term.seen()

    async def relay(self, term: TermClient, *, first: bool) -> tuple[str, str]:  # noqa: C901 — TD-3729
        """Carry one terminal until it ends, and say how: `(ending, why)`, `lost` for the home agent going too.
        `("gone", …)` is the person's own terminal going."""
        attached = time.monotonic()
        seen = not first  # an attach made again says `seen` at input alone

        async def down() -> tuple[str, str]:
            nonlocal seen
            while True:
                try:
                    event = await term.receive()
                except AgentUnavailable:
                    return "lost", LOST_AGENT
                if event.kind == "b":
                    self.drawn = True  # before the write: a part of it may land
                    try:
                        self.write(event.data)
                    except OSError:
                        return "gone", ""
                    await term.ack(len(event.data))
                    if not seen:
                        seen = True
                        await self.see(term)
                elif event.kind == "end":
                    return (event.data if event.data in termwire.ENDINGS else "dead"), event.why

        async def up() -> tuple[str, str]:
            while data := await self.read():
                if time.monotonic() - attached > SEEN_AFTER:
                    await self.see(term)
                await term.keys(data)
            return "gone", ""

        async def sizes() -> None:
            while True:
                if (now := self.size()) != self.sized:
                    self.sized = now
                    await term.size(*now)
                await self.resized.wait()
                self.resized.clear()

        tasks = [asyncio.ensure_future(t) for t in (down(), up(), sizes())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            # `down`'s word stands where both are done: it is the far end's
            return next(t for t in tasks if t in done).result()  # type: ignore[return-value]
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    # -- the whole run --

    async def attach(self) -> Outcome:  # noqa: C901 — TD-3729
        try:
            term = await self.open()  # an agent that is down is the caller's to say (exit 3)
        except AgentUnavailable:
            raise
        except AgentError as e:
            words = str(e)
            if e.data.get("waits") and "is not linked" in words:
                words += ". Run it again when it is"
            return Outcome(1, words)
        first = True
        while True:
            try:
                self.set_raw(discard=not first)
                ending, why = await self.relay(term, first=first)
                self.set_normal(said_goodbye=ending == "left")  # no other ending is one tmux ended by itself
            finally:
                self.set_normal()
                await term.close()
            first = False
            if ending == "left":
                return Outcome(0)
            if ending == "gone":
                return Outcome(128 + signal.SIGHUP)
            if ending == "dead":
                return Outcome(
                    1,
                    f"could not attach to {self.address} ({why}): the pane is gone — killed, or the server restarted",
                )
            then = (
                "the terminal opens again when it does"
                if why == LOST_AGENT
                else "the terminal opens again when it is"
                if "is not linked" in why
                else "trying again"
            )
            self.write(f"\r\n{why} — {then}. Ctrl+C to leave\r\n".encode())
            while True:
                await asyncio.sleep(RETRY_EVERY)
                try:
                    term = await self.open()
                    break
                except AgentUnavailable:
                    continue
                except AgentError as e:
                    if not e.data.get("waits"):
                        return Outcome(1, str(e))

    async def run(self) -> Outcome:
        loop = asyncio.get_running_loop()
        left: asyncio.Future[int] = loop.create_future()

        def leave(signum: int) -> None:
            if not left.done():
                left.set_result(signum)

        signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        for signum in signals:
            loop.add_signal_handler(signum, leave, signum)
        loop.add_signal_handler(signal.SIGWINCH, self.resized.set)
        task = asyncio.ensure_future(self.attach())
        try:
            await asyncio.wait({task, left}, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return task.result()
            return Outcome(128 + left.result())
        finally:
            # cancelling an open not yet answered closes its connection, which is how the home ends it at the node
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
            self.set_normal()
            for signum in (*signals, signal.SIGWINCH):
                loop.remove_signal_handler(signum)


def focus(address: str, *, caller: str | None, fd_in: int = 0, fd_out: int = 1) -> Outcome:
    """Attach this terminal to the machine node's session `address` (`<id>@<host>`) until it ends or is left.
    Raises `AgentUnavailable` when the home agent does not answer the first attach."""

    async def run() -> Outcome:
        return await _Focus(address, caller, fd_in, fd_out).run()

    return asyncio.run(run())
