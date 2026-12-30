"""A machine node's half of a terminal over the link (design §4.6 *The terminal to a machine node travels over the
node's link*): the helpers it keeps open, one a terminal, and the relay between each and the home, by a window of
`termwire.WINDOW` each way."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
from collections.abc import Callable, Mapping
from typing import Any

from sessionorc import link, naming, termwire
from sessionorc.models import Session

log = logging.getLogger("shiftlead.agent")

HELPER_ENDS_WITHIN = 2.0  # seconds a helper has to end on its closed stdin before it is killed
HELPER_LIMIT = 1 << 17  # the pipe's line limit: the largest `t` line, and a bound on what waits unread


class _Terminal:
    def __init__(self, term: str, sid: str, kind: str, mux: link.Mux, sender: link.TermSender):
        self.term, self.sid, self.kind, self.mux, self.sender = term, sid, kind, mux, sender
        self.given_up = asyncio.Event()  # the home's `term_end`, or the link going: nothing more is sent of it
        self.acked = asyncio.Event()
        self.unacked_out = 0  # bytes of pane output the home has not said it took
        self.unacked_in = 0  # bytes of keys not yet written to the helper
        self.sent = 0
        self.received = 0
        self.inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.fault = ""  # why it is ended as `dead`, when the far end misbehaved


class NodeTerminals:
    def __init__(self, host: str, records: Callable[[], Mapping[str, Session]], socket_name: Callable[[], str | None]):
        self.host, self.records, self.socket_name = host, records, socket_name
        self.held: dict[str, _Terminal] = {}  # counted against `termwire.MOST` until its helper has gone
        self.senders: dict[link.Mux, link.TermSender] = {}
        self.tasks: set[asyncio.Task[None]] = set()

    async def open(self, mux: link.Mux, params: dict[str, Any]) -> dict[str, Any]:
        """`term_open {term, id, kind, read_only, cols, rows}`: answered once the helper runs, refused in words. The
        `term` is noted and counted before the first await, so a `term_end` that comes while the helper starts finds
        it and no attach is made."""
        term, kind = str(params.get("term") or ""), str(params.get("kind") or "")
        sid, where = naming.split_address(str(params.get("id") or ""))
        grid = termwire.size([params.get("cols"), params.get("rows")])
        if not term or term in self.held or kind not in termwire.KINDS or grid is None:
            raise link.LinkError("term_open: not a terminal this node can open")
        if where and where != self.host:
            raise link.LinkError(f"{params.get('id')} is not on {self.host}: not my host")
        record = self.records().get(sid)
        if record is None:
            raise link.LinkError(f"no such session {sid}")
        if record.state == "closed" or not record.pane:
            raise link.LinkError("this session's pane is gone")
        if len(self.held) >= termwire.MOST:
            raise link.LinkError(
                f"{self.host} has {termwire.MOST} terminals open from here, the most one link carries: close one"
            )
        sender = self.senders.get(mux) or self.senders.setdefault(mux, link.TermSender(mux))
        t = self.held[term] = _Terminal(term, sid, kind, mux, sender)
        proc: asyncio.subprocess.Process | None = None
        served = False  # `_serve` owns the helper and the place from then on
        try:
            try:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "sessionorc.terminal",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    limit=HELPER_LIMIT,
                )
            except OSError as e:
                raise link.LinkError(f"could not start a terminal on {self.host}: {e}") from None
            if t.given_up.is_set():  # no `open` line: the helper ends on its closed stdin without attaching
                await self._end_helper(proc)
                raise link.LinkError("the terminal was given up before it opened")
            opening = {
                "session": sid,
                "socket": self.socket_name(),
                "kind": kind,
                "read_only": bool(params.get("read_only")),
                "cols": grid[0],
                "rows": grid[1],
            }
            assert proc.stdin is not None
            proc.stdin.write((json.dumps({"open": opening}) + "\n").encode())
            task = asyncio.ensure_future(self._serve(t, proc))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            served = True
        finally:
            # whatever stopped the open, the link going while it waited among them (`Mux.close` cancels it)
            if not served:
                if proc is not None and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                self.held.pop(term, None)
        log.info("term open %s@%s %s", sid, self.host, kind)
        return {}

    def message(self, params: dict[str, Any]) -> None:
        """A `term` from the home, put on its terminal's queue at once. One for a terminal not held is dropped."""
        t = self.held.get(str(params.get("term") or ""))
        if t is None or t.given_up.is_set():
            return
        if "ack" in params:
            t.unacked_out = max(0, t.unacked_out - termwire.count(params["ack"]))
            t.acked.set()
        elif (data := termwire.piece(params.get("b"))) is not None:
            t.received += len(data)
            t.unacked_in += len(data)
            if t.unacked_in > 2 * termwire.WINDOW:
                log.warning("term %s@%s: the home sent past twice the limit: ended", t.sid, self.host)
                t.fault = "the home sent past twice the limit"
                t.acked.set()
                t.inbox.put_nowait({})  # wakes the writer, which ends the terminal
                return
            t.inbox.put_nowait({"b": params["b"]})
        elif isinstance(text := params.get("t"), str) and len(text) <= termwire.TEXT_MAX:
            t.inbox.put_nowait({"t": text})
        elif (grid := termwire.size(params.get("size"))) is not None:
            t.inbox.put_nowait({"size": grid})

    def end(self, params: dict[str, Any]) -> None:
        """The home's `term_end`; ignored for a `term` this node does not hold."""
        if (t := self.held.get(str(params.get("term") or ""))) is not None:
            self._give_up(t)

    def close_all(self, mux: link.Mux | None = None) -> None:
        """The link went: every helper of it is ended (its stdin closed, killed after two seconds). Only the attach
        ends; the session goes on."""
        for t in list(self.held.values()):
            if mux is None or t.mux is mux:
                self._give_up(t)
        for m in [m for m in self.senders if m.closed]:
            del self.senders[m]

    def _give_up(self, t: _Terminal) -> None:
        t.sender.drop(t.term)
        t.given_up.set()

    async def _serve(self, t: _Terminal, proc: asyncio.subprocess.Process) -> None:
        out = asyncio.ensure_future(self._from_helper(t, proc))
        keys = asyncio.ensure_future(self._to_helper(t, proc))
        over = asyncio.ensure_future(t.given_up.wait())
        ending = ("lost", "the terminal's helper ended without saying how")
        try:
            done, _ = await asyncio.wait({out, keys, over}, return_when=asyncio.FIRST_COMPLETED)
            if t.fault:
                ending = ("dead", t.fault)
            elif out in done:
                ending = out.result()
            elif keys in done:
                # the helper took no more: its own last word says why, if it gets there
                with contextlib.suppress(TimeoutError):
                    ending = await asyncio.wait_for(asyncio.shield(out), HELPER_ENDS_WITHIN)
        except Exception:  # noqa: BLE001 — a fault in the relay ends this terminal, and says so
            log.exception("term %s@%s: the relay failed", t.sid, self.host)
        finally:
            for task in (out, keys, over):
                task.cancel()
            await asyncio.gather(out, keys, over, return_exceptions=True)
            if t.given_up.is_set():
                ending = (ending[0], "given up by the home")
            else:
                t.sender.put(t.term, "term_end", ending=ending[0], why=ending[1])
            await self._end_helper(proc)
            self.held.pop(t.term, None)
            log.info(
                "term end %s@%s %s: %s (%d bytes out, %d in)", t.sid, self.host, t.kind, ending[1], t.sent, t.received
            )

    async def _from_helper(self, t: _Terminal, proc: asyncio.subprocess.Process) -> tuple[str, str]:
        """The helper's lines to the home's sender; past the window the helper is not read, so the pane's output
        waits in tmux. Returns how it ended."""
        assert proc.stdout is not None
        while raw := await proc.stdout.readline():
            got = json.loads(raw)
            if (data := termwire.piece(got.get("b"))) is not None:
                while t.unacked_out + len(data) > termwire.WINDOW:
                    t.acked.clear()
                    await t.acked.wait()
                t.unacked_out += len(data)
                t.sent += len(data)
                t.sender.put(t.term, "term", b=got["b"])
            elif isinstance(got.get("t"), str):
                await t.sender.room(t.term, termwire.QUEUED_T)
                t.sender.put(t.term, "term", t=got["t"])
            elif isinstance(end := got.get("end"), dict):
                return str(end.get("ending")), str(end.get("why"))
        return "lost", "the terminal's helper ended without saying how"

    async def _to_helper(self, t: _Terminal, proc: asyncio.subprocess.Process) -> None:
        """The home's messages to the helper; keys are acked once written. Returns when the helper takes no more."""
        assert proc.stdin is not None
        try:
            while True:
                message = await t.inbox.get()
                if t.fault:
                    return
                proc.stdin.write((json.dumps(message) + "\n").encode())
                await proc.stdin.drain()
                if (data := termwire.piece(message.get("b"))) is not None:
                    t.unacked_in -= len(data)
                    await t.mux.notify("term", term=t.term, ack=len(data))
        except (ConnectionError, OSError, link.LinkClosed):
            return

    async def _end_helper(self, proc: asyncio.subprocess.Process) -> None:
        """Close its stdin, read away what it still says, and kill it if it has not gone within two seconds."""
        assert proc.stdin is not None and proc.stdout is not None
        with contextlib.suppress(Exception):
            proc.stdin.close()

        async def gone() -> None:
            with contextlib.suppress(ValueError):
                while await proc.stdout.read(1 << 16):
                    pass
            await proc.wait()

        try:
            await asyncio.wait_for(gone(), HELPER_ENDS_WITHIN)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
