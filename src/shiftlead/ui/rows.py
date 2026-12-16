"""The rows a page draws, kept once by the UI process (design §4.4 *The rows a page draws*, §4.5 *Responsiveness*
rule 1; TD-3192, TD-3217).

What the Inbox, the Queue, a card's page, `/api/person/inbox` and a ledger row's fold draw from the ledger, the
boards, the person inbox and the home's `queue` reading — every open board row with its standing and doer, the
`queue` reading itself, and **a person's view** of them by name (the ledger's rows that wait on them, `ledger`, and
the cards' mail, `sections` and `later`) — is derived here, on a worker thread, and never by a request: a request
takes the reading from memory. The `RowsKeeper` builds it at the UI's start and keeps it as long as the UI process
runs, not as long as a page's stream is open, so the first page after an idle hour finds it.

**When it builds.** An input that carries a revision — a `repos`, `inbox` or `queue` event, a `gone`, a press this
process answered, a settings write (`stir`) — asks for a build at once; a session's delta that moves what a row reads
(`SHAPE_KEYS`, `LIGHT_KEYS`) is gathered for `GATHER` seconds, as a recount is; the minute builds for what falls due.
One build runs at a time and at most one waits, whatever the burst. A build that fails — the host agent down, or a
surprise inside the build — keeps the rows last built, is logged (its first failure, and each new reason, with the
traceback; its recovery), and is tried again after `RETRY`. While builds fail with none ever kept (`failing`), a read
answers `None` at once and the request derives, as a process with no keeper does, so the page says what the
derivation meets rather than *still loading* for good.

**What it was made from.** A build answers, beside its rows, `counts` — each repo reading's `n`, the person inbox's
`rev` and the rank's serial it was made from (`readcount`), each the lower of the `repos` reading's and the `queue`
reading's where the queue names it — and `whole`, whether its `queue` reading was derived from the repo readings it
read (or names no counts, as one held after a restart does).

**What a request waits for.** A request before the first build waits for it, `WAIT` seconds at most, and is
answered `None` past it: the page is drawn as still loading, never a list's empty state, and re-reads on `rows`
(`ao card`'s road and the counts, which have no such note, derive). `WAIT` bounds a request, not a read: one that
reads the kept rows more than once passes each read what its first wait left (`get`'s `wait`). A
request that names counts — a press's, which the home answered and this process handed the page (`COOKIE`), or a
`queue` reading's the page read — waits, `WAIT` at most, for rows made from readings at or past them, so a re-read
after a press, made here, by another process or by `ao`, never draws its row back (§4.5 *Responsiveness* rule 1).
An operation's end (an `op` event, TD-3193), which no counts a page holds name, makes every read wait, `WAIT` at
most, for a build begun after it (`pressed`, until TD-3255). While the last build to end failed, no read waits: the
host agent cannot be read, and the rows last built, or none, are the answer.

**`rev`** moves when a whole build's rows differ from the last kept, or when a `queue` event came since the last
build; a build that is not whole keeps its rows but leaves the move to the next whole one, so a page that re-reads on
`rows` never draws the repo readings past the cards under them. Every page's stream is sent `{event: "rows", rev}`
when it moves, as `counts` is, and a page re-reads on it.

**Its time** is kept as a page's steps are (`timing.RECENT["rows"]`, the last `timing.KEPT` builds), answered by
each page as `X-Rows-Build`, and appended to the home's rows file (`keep`, `timing.keep_build`) as a `rows` line,
which the smoke's note tells against §4.5's 200 ms — a file of its own, never TD-3191's press file, whose presses a
build a minute would push out of the week."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import pickle
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from sessionorc import readcount
from sessionorc.client import LocalClient

from . import timing
from .org import LIGHT_KEYS, SHAPE_KEYS

KEEP = True  # off, the keeper builds nothing and every read derives, as before it (the suite's default, TD-3192)
GATHER = 5.0  # seconds a session's delta waits for others: a burst of deltas is one build
TICK = 60.0  # the minute's build, for what falls due
RETRY = 5.0  # a failed build, or a lost subscription, is tried again after this
WAIT = 2.0  # the most a request waits for a first build, or for rows at or past the counts it names
SEND_WAIT = 2.0  # one page's socket that takes longer than this to take a push is skipped, not waited on
COOKIE = "rows_at"  # the counts a press was answered with, handed to the page for its re-reads (TD-3217)
COOKIE_AGE = 10  # seconds the page sends them: past the wait's bound, short of a later press's

Build = Callable[[], Awaitable[dict[str, Any]]]
log = logging.getLogger("uvicorn.error")  # the logger uvicorn already shows on the console


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _shape(s: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(json.dumps(s.get(k), sort_keys=True, default=str) for k in SHAPE_KEYS + LIGHT_KEYS)


def made_from(repos: Any, inbox_rev: Any, queue_counts: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """A build's `counts` and `whole` (module docstring), from the `repos` reading it read (each view's `n`), the
    person inbox's `rev` and the `queue` reading's `counts`. A reading with no `n` (an older home) names none."""
    n = {str(root): v["n"] for root, v in (repos or {}).items() if isinstance(v, dict) and v.get("n") is not None}
    counts: dict[str, Any] = {"n": n, "rev": inbox_rev, "rank": None}
    if not queue_counts:
        return counts, True
    qn = queue_counts.get("n") or {}
    whole = readcount.at_or_past({"n": qn, "rev": queue_counts.get("rev")}, {"n": n, "rev": inbox_rev})
    counts["n"] = {r: min(v, qn[r]) if qn.get(r) is not None else v for r, v in n.items()}
    if queue_counts.get("rev") is not None and inbox_rev is not None:
        counts["rev"] = min(inbox_rev, queue_counts["rev"])
    counts["rank"] = queue_counts.get("rank")
    return counts, whole


def said(raw: str | None) -> dict[str, Any] | None:
    """The counts a page's request names (`COOKIE`'s value), None for none or for one that does not read."""
    if not raw:
        return None
    try:
        got = json.loads(raw)
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def later(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The later of two counts, count by count: what a request waits for when it names two."""
    if not a or not b:
        return dict(a or b) if (a or b) else None
    n = dict(a.get("n") or {})
    for r, v in (b.get("n") or {}).items():
        n[r] = v if n.get(r) is None else max(n[r], v)
    out: dict[str, Any] = {"n": n}
    for k in ("rev", "rank"):
        xs = [x for x in (a.get(k), b.get(k)) if x is not None]
        out[k] = max(xs) if xs else None
    return out


class RowsKeeper:
    """The kept `rows` reading (module docstring). `build()` derives it — a dict of rows, with its `counts` and
    `whole` beside them, which the keeper takes off — on the host agent's readings; `streams()` gives every page's
    open stream (the counts keeper's), which a moved `rev` is pushed to; `moved()` is told after each move (the counts
    recount from the kept rows); `keep(record)` is given each build's time, a `rows` line for the rows file."""

    def __init__(
        self,
        build: Build,
        client: Callable[[], LocalClient] = LocalClient,
        streams: Callable[[], Iterable[Any]] = tuple,
        moved: Callable[[], None] | None = None,
        omit: tuple[str, ...] = (),
        keep: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._build = build
        self._omit = omit  # a `repos` event is only an ask here: sent without what no page draws
        self._client = client
        self._streams = streams
        self._moved = moved
        self._keep = keep
        self._blob: bytes | None = None  # the kept reading, pickled: every read is its own copy, never shared
        self._kept: dict[str, Any] | None = None  # …and as built, compared with the next build's
        self.counts: dict[str, Any] | None = None  # what the kept reading was made from (`made_from`)
        self.rev = 0
        self.builds = 0  # builds that kept a reading
        self.took_ms: float | None = None  # the last build's time
        self._queue_moved = False  # a `queue` event since the last build: the next whole one moves `rev`
        self._unsaid = False  # a build that was not whole changed the rows: the next whole one moves `rev`
        self._due: float | None = None  # when the next build is due (monotonic), None for none asked
        self._failed = False  # whether the last build to end failed
        self.error: str | None = None  # why the last build to end failed, None once one has kept a reading
        self._ends = 0  # builds ended, kept or failed
        self._ended_ops = 0  # operations heard ended (`pressed`)
        self._kept_ops = 0  # …as many as had been when the kept reading's build began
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

    @property
    def failing(self) -> bool:
        """Whether builds fail with no reading ever kept: a read then derives, never waits on *still loading*."""
        return self._failed and self._blob is None

    def ready(self, at: Mapping[str, Any] | None = None) -> bool:
        """Whether a reading is kept, made from readings at or past `at`."""
        return self._blob is not None and self._kept_ops >= self._ended_ops and readcount.at_or_past(self.counts, at)

    async def get(self, at: Mapping[str, Any] | None = None, wait: float | None = None) -> dict[str, Any] | None:
        """The kept reading, a copy of its own; None before a first build that has not come within `wait`. A read
        that names counts (`at`) waits — `wait` at most — for rows made from readings at or past them, and asks for
        a build. While the last build to end failed, a read waits for none, or for the one build it asks where it
        names counts (a press after the failure), and no longer."""
        if not KEEP:
            return None
        self.start()
        deadline = time.monotonic() + (WAIT if wait is None else wait)
        asked, ends = False, self._ends
        while not self.ready(at):
            if self._failed and (at is None or self._ends > ends):  # the host agent cannot be read: no wait
                break
            if not asked and (self._blob is not None or self._failed):  # behind what it names: a build of its own
                self._ask(urgent=True)
                asked, ends = True, self._ends
            left = deadline - time.monotonic()
            if left <= 0:
                break
            built = self._built
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(built.wait(), left)
        return pickle.loads(self._blob) if self._blob is not None else None

    def pressed(self) -> None:
        """A press's operation ended (TD-3193), whose end the counts its press was answered with do not name: a build
        at once, and every read waits — `WAIT` at most — for one begun after it, so the page's re-read on the end
        draws what it wrote or the failure's line."""
        self._ended_ops += 1
        self._ask(urgent=True)

    def stir(self) -> None:
        """An input moved that the keeper may not hear pushed — a press this process answered, the person's
        settings written through it: a build at once."""
        self._ask(urgent=True)

    # ---- the builds ----

    def _ask(self, urgent: bool) -> None:
        now = time.monotonic()
        at = now if urgent else now + GATHER
        self._due = at if self._due is None else min(self._due, at)
        self._wake.set()

    async def build_once(self) -> bool:
        """One build now; whether it kept a reading. A build that fails keeps the rows last built."""
        queue_moved, ops = self._queue_moved, self._ended_ops
        self._queue_moved = False
        t0 = time.perf_counter()
        # in a context of its own: what the build sets for its reads (`_DERIVING`, its memo) never reaches this
        # task's, whose `moved` starts the counts' recount
        task = asyncio.get_running_loop().create_task(self._build(), context=contextvars.Context())
        try:
            got = await asyncio.shield(task)
        except asyncio.CancelledError:
            task.cancel()
            raise
        except Exception as e:  # noqa: BLE001 — the host agent down, or a surprise: the rows last built stand
            self._queue_moved = self._queue_moved or queue_moved
            why = f"{type(e).__name__}: {e}"
            if why != self.error:  # its first failure, or a new reason: logged once, not every RETRY
                log.warning("rows: the build failed (%s), the rows last built stand", why, exc_info=True)
            self.error = why
            self._ended(failed=True)
            return False
        took = (time.perf_counter() - t0) * 1000
        counts, whole = got.pop("counts", None), bool(got.pop("whole", True))
        self.took_ms, self.builds = took, self.builds + 1
        timing.RECENT.setdefault("rows", deque(maxlen=timing.KEPT)).append({"build": round(took, 1)})
        if self._keep is not None:  # the rows file, told against 200 ms by the smoke's note (§4.5, TD-3217)
            with contextlib.suppress(Exception):
                await asyncio.to_thread(self._keep, {"at": _now(), "control": "rows", "build_ms": round(took, 1)})
        moved = got != self._kept or queue_moved or self._unsaid
        self._kept, self._blob, self.counts, self._kept_ops = got, pickle.dumps(got), counts, ops
        if self.error is not None:
            log.info("rows: a build kept a reading again, after %s", self.error)
            self.error = None
        self._ended(failed=False)
        if moved and not whole:  # the repo readings past the cards under them: the next whole build says it
            self._unsaid, self._queue_moved = True, self._queue_moved or queue_moved
            return True
        if moved:
            self._unsaid = False
            self.rev += 1
            if self._moved is not None:
                self._moved()
            await self._push({"event": "rows", "rev": self.rev})
        return True

    def _ended(self, failed: bool) -> None:
        self._failed, self._ends = failed, self._ends + 1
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
