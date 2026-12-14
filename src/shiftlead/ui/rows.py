"""The rows a page draws, kept once by the UI process (design §4.4 *The rows a page draws*, §4.5 *Responsiveness*
rule 1; TD-3192).

What the Inbox, the Queue, a card's page, `/api/person/inbox` and a ledger row's fold draw from the ledger and the
boards — the ledger's rows that wait on a person (`ledger_for_you`) and every open board row with its standing and
doer (`board_reading`) — is derived here, on a worker thread, and never by a request: a request takes the reading
from memory. The `RowsKeeper` builds it at the UI's start and keeps it as long as the UI process runs, not as long as
a page's stream is open, so the first page after an idle hour finds it.

**When it builds.** An input that carries a revision — a `repos`, `inbox` or `queue` event, a `gone`, a press this
process answered (`pressed`), a settings write (`stir`) — asks for a build at once; a session's delta that moves
what a row reads (`SHAPE_KEYS`, `LIGHT_KEYS`) is gathered for `GATHER` seconds, as a recount is; the minute builds
for what falls due. One build runs at a time and at most one waits, whatever the burst. A build that fails — the
host agent down — keeps the rows last built, and is tried again after `RETRY`.

**What a request waits for.** A request before the first build waits for it, `WAIT` seconds at most. A request
after a press this process answered — refused or failed as well as done, since a press's `applying` mark is drawn
while it runs and cleared when it ends whatever its end — waits, `WAIT` seconds at most, for a build begun after that
press ended, so a re-read after a press never draws its row back (§4.5 *Responsiveness* rule 1). A build that failed
after what a read waits for was asked answers it at once: while the host agent cannot be read, no read waits. Past
the wait it reads what is kept.

**`rev`** moves when a build's rows differ from the last kept, or when a `queue` event came since the last build (a
Queue card's reading is read with the rows, so a page's re-read on `rows` stands for both); every page's stream is
sent `{event: "rows", rev}` when it moves, as `counts` is, and a page re-reads its `part=1` on it.

**Its time** is kept as a page's steps are (`timing.RECENT["rows"]`, the last `timing.KEPT` builds) and each page
that reads it answers `X-Rows-Build` with the last build's milliseconds, for a reader; nothing tells it against
§4.5's 200 ms yet (TD-3217, by TD-3191's file and the smoke's note)."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import pickle
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from sessionorc.client import LocalClient

from . import timing
from .org import LIGHT_KEYS, SHAPE_KEYS

KEEP = True  # off, the keeper builds nothing and every read derives, as before it (the suite's default, TD-3192)
GATHER = 5.0  # seconds a session's delta waits for others: a burst of deltas is one build
TICK = 60.0  # the minute's build, for what falls due
RETRY = 5.0  # a failed build, or a lost subscription, is tried again after this
WAIT = 2.0  # the most a request waits for a first build, or for a build begun after a press
SEND_WAIT = 2.0  # one page's socket that takes longer than this to take a push is skipped, not waited on

Build = Callable[[], Awaitable[dict[str, Any]]]

# what a press this process answered can write: the ledger, a board, the person inbox, the rank (§4.5a)
PRESS_PATHS = ("/api/person/", "/api/sessions/person/", "/api/rank/", "/api/ledger/", "/api/entry/")


def _shape(s: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(json.dumps(s.get(k), sort_keys=True, default=str) for k in SHAPE_KEYS + LIGHT_KEYS)


def a_press(method: str, path: str) -> bool:
    """Whether a request this process answered was a press whose write a page's rows can draw: a write on one of
    `PRESS_PATHS`, whatever its status or end — a refused or failed press clears the `applying` mark a build during
    it kept, and the re-read that puts its row back must not draw that mark (§4.4 *A press is drawn as it lands*)."""
    return method not in ("GET", "HEAD", "OPTIONS") and path.startswith(PRESS_PATHS)


class RowsKeeper:
    """The kept `rows` reading (module docstring). `build()` derives it — `{"board": (rows, note), "ledger": lf}` —
    on the host agent's readings; `streams()` gives every page's open stream (the counts keeper's), which a moved
    `rev` is pushed to; `moved()` is told after each move (the counts recount from the kept rows)."""

    def __init__(
        self,
        build: Build,
        client: Callable[[], LocalClient] = LocalClient,
        streams: Callable[[], Iterable[Any]] = tuple,
        moved: Callable[[], None] | None = None,
        omit: tuple[str, ...] = (),
    ) -> None:
        self._build = build
        self._omit = omit  # a `repos` event is only an ask here: sent without what no page draws
        self._client = client
        self._streams = streams
        self._moved = moved
        self._blob: bytes | None = None  # the kept reading, pickled: every read is its own copy, never shared
        self._kept: dict[str, Any] | None = None  # …and as built, compared with the next build's
        self.rev = 0
        self.builds = 0  # builds that kept a reading
        self.took_ms: float | None = None  # the last build's time
        self._asked = 0  # presses this process answered
        self._built_for = 0  # the presses the kept reading was built after
        self._queue_moved = False  # a `queue` event since the last build: the next one moves `rev`
        self._due: float | None = None  # when the next build is due (monotonic), None for none asked
        self._failed = False  # whether the last build to end failed
        self._tried_for = 0  # the presses that last build began after
        self._wake = asyncio.Event()
        self._built = asyncio.Event()  # set, and replaced, at each build's end
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- the reads a request makes ----

    def start(self) -> None:
        """Run the keeper from here on: its first build at once. Idempotent; started at the UI's first request."""
        if not KEEP:
            return
        loop = asyncio.get_running_loop()
        if self._loop is not loop:  # a loop of its own (a test's client per request): the events are that loop's
            self._loop, self._task, self._wake, self._built = loop, None, asyncio.Event(), asyncio.Event()
        if self._task is None or self._task.done():
            self._ask(urgent=True)
            # a context of its own: never the request's that started it, whose memo and figures end with it
            self._task = loop.create_task(self._run(), context=contextvars.Context())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def get(self, wait: float = WAIT) -> dict[str, Any] | None:
        """The kept reading, a copy of its own; None before a first build that has not come within `wait`. After a
        press this process answered, waits — `wait` at most — for a build begun after it. A build begun after that
        which failed — before the read or during it — ends the wait at once: the host agent cannot be read, and the
        rows last built, or none, are the answer."""
        if not KEEP:
            return None
        self.start()
        need, deadline = self._asked, time.monotonic() + wait
        while self._blob is None or self._built_for < need:
            if self._failed and self._tried_for >= need:
                break
            left = deadline - time.monotonic()
            if left <= 0:
                break
            built = self._built
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(built.wait(), left)
        return pickle.loads(self._blob) if self._blob is not None else None

    def pressed(self) -> None:
        """A press this process answered wrote: a build at once, and the next read waits for it."""
        self._asked += 1
        self._ask(urgent=True)

    def stir(self) -> None:
        """An input the keeper does not hear pushed moved — the person's settings, written through this process."""
        self._ask(urgent=True)

    # ---- the builds ----

    def _ask(self, urgent: bool) -> None:
        now = time.monotonic()
        at = now if urgent else now + GATHER
        self._due = at if self._due is None else min(self._due, at)
        self._wake.set()

    async def build_once(self) -> bool:
        """One build now; whether it kept a reading. A build that fails keeps the rows last built."""
        asked, queue_moved = self._asked, self._queue_moved
        self._queue_moved = False
        t0 = time.perf_counter()
        try:
            got = await self._build()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — the host agent down: the rows last built stand
            self._queue_moved = self._queue_moved or queue_moved
            self._ended(failed=True, asked=asked)
            return False
        took = (time.perf_counter() - t0) * 1000
        self.took_ms, self.builds = took, self.builds + 1
        timing.RECENT.setdefault("rows", deque(maxlen=timing.KEPT)).append({"build": round(took, 1)})
        moved = got != self._kept or queue_moved
        self._kept, self._blob, self._built_for = got, pickle.dumps(got), asked
        self._ended(failed=False, asked=asked)
        if moved:
            self.rev += 1
            if self._moved is not None:
                self._moved()
            await self._push({"event": "rows", "rev": self.rev})
        return True

    def _ended(self, failed: bool, asked: int) -> None:
        self._failed, self._tried_for = failed, asked
        built, self._built = self._built, asyncio.Event()
        built.set()

    async def join(self, ws: Any) -> None:
        """A page's stream opened: it is told the `rev` held now, which its page compares with the one it drew."""
        if self._blob is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(ws.send_text(json.dumps({"event": "rows", "rev": self.rev})), SEND_WAIT)

    async def _push(self, msg: dict[str, Any]) -> None:
        line = json.dumps(msg)

        async def one(ws: Any) -> None:
            with contextlib.suppress(Exception):  # a closing or stalled socket: its own handler cleans up
                await asyncio.wait_for(ws.send_text(line), SEND_WAIT)

        await asyncio.gather(*(one(ws) for ws in list(self._streams())))

    async def _builder(self) -> None:
        while True:
            await self._wake.wait()
            while self._due is not None and (left := self._due - time.monotonic()) > 0:
                self._wake.clear()  # a nearer ask wakes the wait
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), left)
            self._wake.clear()
            if self._due is None:
                continue
            self._due = None  # asks from here on are the one build that waits
            if not await self.build_once():
                self._due = time.monotonic() + RETRY if self._due is None else self._due
                self._wake.set()

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            self._ask(urgent=True)

    async def _run(self) -> None:
        workers = [asyncio.ensure_future(self._builder()), asyncio.ensure_future(self._ticker())]
        try:
            while True:
                try:
                    await self._follow()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 — the host agent went: its events are followed again after RETRY
                    pass
                await asyncio.sleep(RETRY)
        finally:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    async def _follow(self) -> None:
        known: dict[str, tuple[Any, ...]] = {}
        async with self._client() as c:
            with contextlib.suppress(Exception):
                known = {str(s["id"]): _shape(s) for s in await c.call("list")}
            self._ask(urgent=True)  # a (re)subscribed keeper builds at once: what moved meanwhile is unheard
            async for ev in c.subscribe(list(self._omit) or None):
                kind = ev.get("event")
                if kind == "session":
                    s = ev.get("session") or {}
                    shape = _shape(s)
                    if known.get(str(s.get("id"))) != shape:
                        known[str(s.get("id"))] = shape
                        self._ask(urgent=False)
                elif kind == "op":
                    # a press's operation ended (TD-3193): the page that waits on it re-reads, and that re-read
                    # waits for a build begun after it, as one after a press this process answered does
                    if (ev.get("op") or {}).get("state") != "running":
                        self.pressed()
                elif kind in ("inbox", "repos", "queue", "gone"):
                    if kind == "gone":
                        known.pop(str(ev.get("id")), None)
                    if kind == "queue":
                        self._queue_moved = True
                    self._ask(urgent=True)
