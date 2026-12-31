"""A client's end of a terminal over a node's link (design §4.6 *At the home*): `term_open` on a connection of its
own, then that terminal's messages. The web pages' `/term` route and `ao focus` use it."""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
from typing import Any, NamedTuple

from sessionorc import termwire
from sessionorc.client import AgentUnavailable, LocalClient


class Event(NamedTuple):
    """One of: `("b", bytes)`, `("t", str)`, `("end", ending, why)`."""

    kind: str
    data: Any
    why: str = ""


class TermClient:
    def __init__(self, client: LocalClient):
        self._client = client
        self._unacked = 0  # keys the node has not said it wrote
        self._acked = asyncio.Event()
        self._over = False

    @classmethod
    async def open(
        cls, id: str, kind: str, cols: int, rows: int, *, sock: Path | None = None, caller: str | None = None
    ) -> TermClient:
        """Raises `AgentError` in the home's words, `data["waits"]` true where trying again helps, and
        `AgentUnavailable` for an agent that does not answer. Cancelled, it closes the connection, which is how the
        home learns the terminal is no longer wanted."""
        client = LocalClient(sock=sock, caller=caller)
        await client.__aenter__()
        try:
            await client.call("term_open", _timeout=3 * termwire.OPEN_WITHIN, id=id, kind=kind, cols=cols, rows=rows)
        except BaseException:
            await client.__aexit__(None, None, None)
            raise
        return cls(client)

    async def _say(self, message: dict[str, Any]) -> None:
        """A write the connection no longer takes is not raised here: `receive` is what says how it ended."""
        writer = self._client._writer
        assert writer is not None
        if self._over or writer.is_closing():
            return
        with contextlib.suppress(ConnectionError, RuntimeError, OSError):
            writer.write((json.dumps(message) + "\n").encode())
            await writer.drain()

    async def keys(self, data: bytes) -> None:
        """Send keys, waiting while `termwire.WINDOW` bytes are on their way. `receive` must be running, since the
        acks come on it."""
        for i in range(0, len(data), termwire.CUT):
            cut = data[i : i + termwire.CUT]
            while self._unacked + len(cut) > termwire.WINDOW and not self._over:
                self._acked.clear()
                await self._acked.wait()
            self._unacked += len(cut)
            await self._say({"b": termwire.pieces(cut)[0]})

    async def text(self, text: str) -> None:
        if len(text) <= termwire.TEXT_MAX:
            await self._say({"t": text})

    async def size(self, cols: int, rows: int) -> None:
        await self._say({"size": [cols, rows]})

    async def seen(self) -> None:
        await self._say({"seen": True})

    async def ack(self, n: int) -> None:
        """`n` pane bytes are written to where they were going."""
        await self._say({"ack": n})

    async def receive(self) -> Event:
        reader = self._client._reader
        assert reader is not None
        while True:
            try:
                raw = await reader.readline()
                if not raw:
                    raise AgentUnavailable("the host agent closed the terminal's connection")
                got = json.loads(raw)  # an agent that dies part way through a line leaves half of it
            except (ConnectionError, ValueError) as e:
                raise AgentUnavailable(f"the terminal's connection failed: {e}") from e
            if "ack" in got:
                self._unacked = max(0, self._unacked - termwire.count(got["ack"]))
                self._acked.set()
            elif (data := termwire.piece(got.get("b"))) is not None:
                return Event("b", data)
            elif isinstance(got.get("t"), str):
                return Event("t", got["t"])
            elif isinstance(end := got.get("end"), dict):
                self._over = True
                self._acked.set()
                return Event("end", end.get("ending"), str(end.get("why") or ""))

    async def close(self) -> None:
        self._over = True
        self._acked.set()
        await self._client.__aexit__(None, None, None)
