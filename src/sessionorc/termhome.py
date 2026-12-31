"""The home's half of a terminal over a node's link (design §4.6 *The terminal to a machine node travels over the
node's link*): `term_open` on a connection of its own, which then carries that terminal's messages between the client
and the node's link, and what the home believes of a node's."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import secrets
from collections.abc import Callable
from typing import Any

from sessionorc import link, termwire

log = logging.getLogger("shiftlead.agent")

END_READ_WITHIN = 5.0  # seconds the client is given to close its end once it has been told how the terminal ended


class TermConn:
    """The connection a `term_open` is being asked on: set by the server, filled by the RPC once a terminal is open."""

    def __init__(self) -> None:
        self.terminal: HomeTerminal | None = None


TERM_CONN: contextvars.ContextVar[TermConn | None] = contextvars.ContextVar("term_conn", default=None)


class HomeTerminal:
    def __init__(self, term: str, sid: str, host: str, kind: str, mux: link.Mux, sender: link.TermSender):
        self.term, self.sid, self.host, self.kind, self.mux, self.sender = term, sid, host, kind, mux, sender
        self.to_client: asyncio.Queue[dict[str, Any]] = asyncio.Queue()  # bounded by the window the node keeps
        self.over = False  # the node ended it, or the link went: no `term_end` is owed the node
        self.unacked_out = 0  # pane bytes the client has not said it took
        self.unacked_in = 0  # keys the node has not said it wrote
        self.out = 0
        self.into = 0
        self.why = "the client closed it"

    def end(self, ending: str, why: str) -> None:
        """Tell the client how it ended, after what is queued for it."""
        if not self.over:
            self.over, self.why = True, why
            self.to_client.put_nowait({"end": {"ending": ending, "why": why}})


class HomeTerminals:
    def __init__(self, seen: Callable[[str], None]):
        self.seen = seen  # `seen(host)`: a person looked at or used one of this node's terminals today
        self.held: dict[str, HomeTerminal] = {}
        self.senders: dict[link.Mux, link.TermSender] = {}

    async def open(
        self, mux: link.Mux, sid: str, host: str, kind: str, read_only: bool, cols: int, rows: int
    ) -> HomeTerminal:
        """Ask `host` for a terminal on its session `sid`. Raises `TimeoutError` past `termwire.OPEN_WITHIN`,
        `link.LinkClosed` for a link that went, and `link.LinkError` in the node's words. One given up, for any of
        those or a client that went, is ended at the node."""
        sender = self.senders.get(mux) or self.senders.setdefault(mux, link.TermSender(mux))
        term = secrets.token_hex(8)
        t = self.held[term] = HomeTerminal(term, sid, host, kind, mux, sender)
        try:
            await mux.request(
                "term_open",
                timeout=termwire.OPEN_WITHIN,
                term=term,
                id=sid,
                kind=kind,
                read_only=read_only,
                cols=cols,
                rows=rows,
            )
        except BaseException:
            self.give_up(t)
            raise
        log.info("term open %s@%s %s", sid, host, kind)
        return t

    def give_up(self, t: HomeTerminal) -> None:
        """Forget `t`, and tell its node to end it where the link is up and the node has not ended it itself. The
        `term_end` is written at once, never behind the terminal's own queue, which is dropped."""
        if self.held.pop(t.term, None) is None:
            return
        t.sender.drop(t.term)
        if not t.over and not t.mux.closed:
            task = asyncio.ensure_future(self._say(t.mux, "term_end", term=t.term, ending="left", why=t.why))
            task.add_done_callback(lambda _: None)

    async def _say(self, mux: link.Mux, method: str, **params: Any) -> None:
        with contextlib.suppress(link.LinkClosed, link.LinkError):
            await mux.notify(method, **params)

    def from_node(self, mux: link.Mux, method: str, params: dict[str, Any]) -> None:
        """A node's `term` or `term_end`, queued before its handler's first await. One naming a terminal the home did
        not open on that node is dropped."""
        t = self.held.get(str(params.get("term") or ""))
        if t is None or t.mux is not mux or t.over:
            return
        if method == "term_end":
            ending = params.get("ending")
            t.end(ending if ending in termwire.ENDINGS else "dead", str(params.get("why") or "")[:300])
        elif "ack" in params:
            n = termwire.count(params["ack"])
            t.unacked_in = max(0, t.unacked_in - n)
            if n:
                t.to_client.put_nowait({"ack": n})
        elif (data := termwire.piece(params.get("b"))) is not None:
            t.unacked_out += len(data)
            t.out += len(data)
            if t.unacked_out > 2 * termwire.WINDOW:
                self._fault(t, "the node sent past twice the limit")
                return
            t.to_client.put_nowait({"b": params["b"]})
        elif (text := termwire.bridge_text(params.get("t"))) is not None:
            t.to_client.put_nowait({"t": text})

    def _fault(self, t: HomeTerminal, why: str) -> None:
        log.warning("term %s@%s: %s: ended", t.sid, t.host, why)
        t.end("dead", why)
        task = asyncio.ensure_future(self._say(t.mux, "term_end", term=t.term, ending="dead", why=why))
        task.add_done_callback(lambda _: None)

    def link_gone(self, mux: link.Mux, words: str) -> None:
        """Every terminal of a link that went is `lost`, with `words`, since nothing can cross it."""
        for t in list(self.held.values()):
            if t.mux is mux:
                t.end("lost", words)
        self.senders.pop(mux, None)

    async def stream(self, t: HomeTerminal, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:  # noqa: C901 — TD-3721
        """The client's connection, from the reply on: the terminal's messages and nothing else, until either side
        ends it. After the `end` is written the connection is read on until the client closes it: a close with its
        acks still coming would fail its next write, and lose it the `end` it had not read yet."""

        async def down() -> None:
            while True:
                message = await t.to_client.get()
                writer.write((json.dumps(message) + "\n").encode())
                await writer.drain()
                if "end" in message:
                    return

        async def up() -> None:
            while raw := await reader.readline():
                try:
                    got = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(got, dict) and not t.over:
                    await self._from_client(t, got)

        tasks = [asyncio.ensure_future(down()), asyncio.ensure_future(up())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if tasks[0] in done and tasks[0].exception() is None:  # the `end` went: the client closes next
                done, _ = await asyncio.wait({tasks[1]}, timeout=END_READ_WITHIN)
            for task in done:
                e = task.exception()
                if e is not None and not isinstance(e, ConnectionError | ValueError | link.LinkClosed):
                    log.error("term %s@%s: its stream failed", t.sid, t.host, exc_info=e)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.give_up(t)
            log.info("term end %s@%s %s: %s (%d bytes out, %d in)", t.sid, t.host, t.kind, t.why, t.out, t.into)

    async def _from_client(self, t: HomeTerminal, got: dict[str, Any]) -> None:
        if "ack" in got:  # written at once: tiny, and in no order with the rest
            n = termwire.count(got["ack"])
            t.unacked_out = max(0, t.unacked_out - n)
            if n:
                await self._say(t.mux, "term", term=t.term, ack=n)
        elif (data := termwire.piece(got.get("b"))) is not None:
            t.unacked_in += len(data)
            t.into += len(data)
            if t.unacked_in > 2 * termwire.WINDOW:
                self._fault(t, "the client sent past twice the limit")
                return
            t.sender.put(t.term, "term", b=got["b"])
        elif isinstance(text := got.get("t"), str) and len(text) <= termwire.TEXT_MAX:
            await t.sender.room(t.term, termwire.QUEUED_T)
            t.sender.put(t.term, "term", t=text)
        elif (grid := termwire.size(got.get("size"))) is not None:
            t.sender.put(t.term, "term", size=grid)
        elif got.get("seen") is True:  # kept here, never passed to the node
            self.seen(t.host)
