"""The events stream's one subscriber, fanned out to every page (design §4.4 *Each reading has one owner*,
*Per-session views*; §4.5 *Live state*; TD-617).

Every page's `/events` socket is a `Stream`: a queue the page's own task drains onto its socket. One
`Fanout` per UI process holds the host agent's subscription — the first stream starts it, the last one's
going stops it — and hands each event to `step` once, which computes what the event costs (the session's
view, its compact form, its rendered card, the groups) once and puts each stream its part: a full stream
the card and, when it can move them, the groups, each part only where it differs from what that stream
was last put (`sent.py`); a light one `{id, state}` or its focus record whole.
`step` runs under the run's lock, as does the groups' coalescing `flush`, so a flush's reading is never
put after a newer delta's. When the groups are made again is `Run.mark`'s (§4.5 *What an open page is sent*).

A run is kept for `KEEP_RUN` seconds after its last stream leaves (§4.5 *The Repo page's own time*, TD-4774): it
keeps the fleet, the readings and the log by the events it is sent, draws nothing and asks the home nothing, and a
stream that joins it is sent what moved since its page was asked for.

A run whose subscription ends — the host agent gone, or a failure — ends every stream it holds, each
page reconnects, and the next stream starts a run of its own, seeded afresh.

The run keeps up with the agent whatever its pace (TD-2500): the subscription is read into `Folded` while a step
runs, which keeps only the newest event of each record, repo, profile and the Queue, each in the place of its first
that waits, and the run's task sets `STREAM`, so a cached reading a step draws from is read again beside it
(`refresh`) rather than waited on. A reading whose read changes what it holds tells every live run
(`Run.reading_moved`), which redraws the records drawn from it and marks the groups for the flush."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from sessionorc.client import AgentUnavailable

from . import uiconf
from .org import HEADS_DELTA_EVERY, HEADS_EVERY, HEADS_IDLE_EVERY
from .partsput import Card, Making, Sent

log = logging.getLogger(__name__)

QUEUE_MAX = 2000  # a page this far behind is ended rather than buffered; it reconnects and reloads
FAILED = "events stream failed; reconnecting"
KEEP_RUN = 60.0  # seconds a run outlives its last stream (§4.5 *The Repo page's own time*, TD-4774)


class Stream:
    """One page's `/events` socket: what the run puts for it, sent in order by `pump`."""

    def __init__(
        self, ws: Any, light: bool = False, focus: str = "", page: str = "", at: str = "", asked: float | None = None
    ) -> None:
        self.ws, self.light, self.focus = ws, light, focus
        self.asked = asked  # when its page was asked for, by this process's monotonic clock (TD-4774); None unknown
        self.page, self.at = page, at  # the `app.js` hash the page loaded and its path, as it says them (TD-694)
        self.sent = Sent()  # what this page was last put (§4.5 *What an open page is sent*)
        self._queue: asyncio.Queue[tuple[str, str | None]] = asyncio.Queue()
        self.ended = False

    def put(self, text: str) -> None:
        if self.ended:
            return
        if self._queue.qsize() >= QUEUE_MAX:
            log.warning("an events stream fell %d messages behind; it is ended to reconnect", QUEUE_MAX)
            self.end()
            return
        self._queue.put_nowait(("send", text))

    def end(self, error: str | None = None) -> None:
        """No more for this page: `pump` sends `error`, when there is one, and returns."""
        if not self.ended:
            self.ended = True
            self._queue.put_nowait(("end", error))

    def message(
        self,
        base: dict[str, Any],
        now: float,
        *,
        card: Card | None = None,
        making: Making | None = None,
        always: bool = False,
    ) -> set[str]:
        """`base` put for this page with what goes in of `card` and `making` (`Sent.message`), and the ids whose
        cards this page must be redrawn."""
        msg, again = self.sent.message(base, now, card=card, making=making, always=always)
        if msg is not None:
            self.put(json.dumps(msg))
        return again

    async def pump(self) -> None:
        while True:
            what, text = await self._queue.get()
            if what == "end":
                if text:
                    with contextlib.suppress(Exception):
                        await self.ws.send_text(json.dumps({"event": "error", "text": text}))
                return
            await self.ws.send_text(text or "")


# design §4.5 *A reconnect reloads once, never in a loop* (TD-692, TD-694): one client address opening
# `/events` from one path more than `OPENS_LIMIT` times in `OPENS_WINDOW` seconds is a page in a loop,
# warned of at most once per address and path every `OPENS_QUIET` seconds.
OPENS_WINDOW, OPENS_LIMIT, OPENS_QUIET = 60.0, 20, 600.0
SAID_MAX = 100  # `page` and `at` come from the client: each is cut to this many characters


class OpenRate:
    """The `/events` accepts per client address and path over the last minute, and when each pair was last
    warned of. Each accept drops what has aged out of both tables, so they hold only the last minute's
    pairs and the last ten minutes' warnings."""

    def __init__(self) -> None:
        self._opens: dict[tuple[str, str], list[float]] = {}
        self._told: dict[tuple[str, str], float] = {}

    def opened(self, addr: str, at: str, now: float) -> int | None:
        """Count one accept; the count when it is past the limit and a warning is due, else None."""
        for k in list(self._opens):
            if not (kept := [t for t in self._opens[k] if now - t < OPENS_WINDOW]):
                del self._opens[k]
            else:
                self._opens[k] = kept
        for k in [k for k, t in self._told.items() if now - t >= OPENS_QUIET]:
            del self._told[k]
        key = (addr, at)
        self._opens.setdefault(key, []).append(now)
        if len(self._opens[key]) > OPENS_LIMIT and key not in self._told:
            self._told[key] = now
            return len(self._opens[key])
        return None


class Every:
    """At most once per `seconds`: `due(now)` is true the first time and then once the time has passed."""

    def __init__(self, seconds: float) -> None:
        self.seconds, self._last = seconds, None

    def due(self, now: float) -> bool:
        if self._last is not None and now - self._last < self.seconds:
            return False
        self._last = now
        return True


# design §4.4 *Per-session views* (TD-2500): the events run, set in its task, so a cached reading the step draws from
# serves its last value and is read again beside the step, never under its lock
STREAM: ContextVar[Run | None] = ContextVar("shiftlead_events_run", default=None)
_RUNS: set[Run] = set()  # the runs whose subscription is open, told when a reading moves


def refresh(
    holder: dict[str, Any],
    due: bool,
    have: bool,
    read: Callable[[], Awaitable[Any]],
    *,
    value: Callable[[], Any] | None = None,
    moved: Callable[[Any, Any], set[str] | None] | None = None,
) -> Awaitable[None]:
    """A cached reading's read, when `due`: awaited, except in the events run (`STREAM`) once there is a reading
    to draw from (`have`), where it runs beside the step, one at a time per `holder` (its `"_reading"` task, held
    to the run's end), and the step goes on with the last reading. A background read that fails keeps the last;
    the next due step tries again. Await the result either way.

    `value` is what the reading holds: when a read, either way, changes it from one it had, every live run is
    told (`Run.reading_moved`) with `moved(before, after)` — the records drawn from it, `None` for every record,
    and the headers alone when `moved` is not given — so a page never keeps what a stale reading drew."""
    if not due:
        return _nothing()
    run = STREAM.get()
    if not (have and run is not None):
        return _watched(read, value, moved)
    t = holder.get("_reading")
    if t is None or t.done():
        holder["_reading"] = run.beside_task(_quiet(_watched(read, value, moved)))
    return _nothing()


async def _nothing() -> None:
    return None


async def _watched(
    read: Callable[[], Awaitable[Any]],
    value: Callable[[], Any] | None,
    moved: Callable[[Any, Any], set[str] | None] | None,
) -> None:
    before = value() if value is not None else None
    await read()
    if value is None or before is None:  # a first reading: nothing was drawn from it yet
        return
    after = value()
    if after != before and _RUNS:
        tell_runs(moved(before, after) if moved is not None else set())


def tell_runs(ids: set[str] | None) -> None:
    """A reading the steps draw from changed (TD-2500): every live run redraws `ids` (`None`, every record) and
    marks its groups (`Run.reading_moved`)."""
    for r in list(_RUNS):
        r.reading_moved(ids)


# the settings are read by more than the run (a page, the team save, the person's own settings): any read that
# changes them redraws every record, since a card draws a team's stop time and the person's settings (TD-2500)
uiconf.listen(lambda: tell_runs(None))


async def _quiet(read: Awaitable[Any]) -> None:
    try:
        await read
    except Exception:  # noqa: BLE001 — the step draws from the last reading, as a step's failure costs its event
        log.warning("an event could not be drawn: a reading beside the events run", exc_info=True)


def fold_key(ev: dict[str, Any], n: int) -> tuple[Any, ...]:
    """What a newer event replaces (TD-2500): a record's delta or `gone` (the newest says what it is), a repo's facts,
    a profile's usage, the Queue's move; any other event (a doing entry, which is added to a log) is its own."""
    kind = ev.get("event")
    if kind in ("session", "gone"):
        sid = (ev.get("session") or {}).get("id") if kind == "session" else ev.get("id")
        if sid:
            return ("record", str(sid))
    elif kind == "repos":
        return ("repos", str(ev.get("root")))
    elif kind == "usage":
        return ("usage", str(ev.get("profile")))
    elif kind == "queue":
        return ("queue",)
    elif kind == "intake":
        return ("intake",)
    elif kind == "redraw":  # a record's redraw, or every record's (`Run.reading_moved`)
        ids = ev.get("ids")
        return ("redraw", None if ids is None else ",".join(map(str, ids)))
    return ("own", n)


class Folded:
    """The subscription's events waiting for a step: a newer event of the same `fold_key` takes the older's
    place in the order, so however fast the agent pushes, what waits is at most one per record, a step draws
    each record's newest delta, and a record pushed again and again is drawn in its turn, never put behind
    the others each time. `close` ends it, with the subscription's failure if it had one."""

    def __init__(self) -> None:
        self._evs: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._ready = asyncio.Event()
        self._n = 0
        self._closed = False
        self._error: BaseException | None = None

    def put(self, ev: dict[str, Any]) -> None:
        self._n += 1
        self._evs[fold_key(ev, self._n)] = ev  # a key already waiting keeps its place
        self._ready.set()

    def close(self, error: BaseException | None = None) -> None:
        self._closed, self._error = True, error
        self._ready.set()

    def __len__(self) -> int:
        return len(self._evs)

    async def get(self) -> dict[str, Any] | None:
        """The oldest waiting event; once closed and drained, None, or the subscription's failure raised —
        what it pushed before it ended is drawn first, as the loop over it drew it."""
        while True:
            if self._evs:
                return self._evs.pop(next(iter(self._evs)))
            if self._closed:
                if self._error is not None:
                    raise self._error
                return None
            self._ready.clear()
            await self._ready.wait()


Step = Callable[["Run", dict[str, Any]], Awaitable[None]]


class Run:
    """One subscription and the fleet it keeps, for the streams that joined it."""

    def __init__(
        self,
        open_client: Callable[[], Any],
        seed: Callable[[], Awaitable[Any]],
        step: Step,
        regroup: Callable[[Any], Awaitable[Making | dict[str, Any]]],
        omit: tuple[str, ...] = (),
        clear: Callable[[], Awaitable[None]] | None = None,
        seeded: Callable[[Run], None] | None = None,
    ) -> None:
        self._open, self._seed, self._step, self._regroup = open_client, seed, step, regroup
        # told once the seed is in, for the streams that joined before it (TD-4775)
        self._seeded = seeded or (lambda run: None)
        self._clear = clear  # awaited before the flush reads the groups: a build of the rows goes first (TD-3463)
        self._omit = omit  # what the subscription's `repos` events leave out (TD-754)
        self.streams: list[Stream] = []
        self.state: Any = None
        self.dirty = asyncio.Event()  # the groups are marked (`mark`); `_flush` makes them
        self._within: float | None = None  # how soon after the last making the marks want them
        self._nearer = asyncio.Event()  # a mark that may shorten the wait `_flush` is in
        self.lock = asyncio.Lock()
        self._at = 0.0  # when the groups were last read
        self.waiting = Folded()  # the subscription's events not yet stepped (TD-2500)
        self._beside: set[asyncio.Task[Any]] = set()  # what runs beside the steps, held to the run's end
        self._soon: dict[str, str] = {}  # `soon`'s keys: "waiting", "running" or "again"
        self.task: asyncio.Task[None] | None = None
        self.expiry: asyncio.TimerHandle | None = None  # ends the run, set while it has no stream (TD-4774)

    def keeps(self) -> bool:
        """Whether the run is kept once its last stream leaves: live, and every read of its seed answered."""
        had = getattr(self.state, "had", None)
        return bool(had) and all(had.values()) and self.task is not None and not self.task.done()

    @property
    def live(self) -> list[Stream]:
        return [s for s in self.streams if not s.ended]

    @property
    def full(self) -> list[Stream]:
        return [s for s in self.live if not s.light]

    def light(self, *, focus: str | None = None, other: str | None = None) -> list[Stream]:
        """The light streams — those focused on `focus`, or those not focused on `other`."""
        out = [s for s in self.live if s.light]
        if focus is not None:
            out = [s for s in out if s.focus == focus]
        if other is not None:
            out = [s for s in out if s.focus != other]
        return out

    def mark(self, *, soon: bool = False) -> None:
        """The groups are to be made again (§4.5 *What an open page is sent*): within `HEADS_EVERY` of the last
        making for `soon` (a reading that moved, a full stream's joining), else within `HEADS_DELTA_EVERY`. The
        nearer of the marks wins."""
        within = HEADS_EVERY if soon else HEADS_DELTA_EVERY
        self._within = within if self._within is None else min(within, self._within)
        self.dirty.set()
        self._nearer.set()

    async def heads(self) -> Making:
        """The groups, read now: the marks are cleared first, so a delta that lands meanwhile marks the next. A
        making that fails marks them again, to be tried `HEADS_EVERY` later."""
        self._unmark()
        self._at = self._clock()
        try:
            got = await self._regroup(self.state)
            return got if isinstance(got, Making) else Making(got)
        except Exception:
            self.mark(soon=True)
            raise

    def _unmark(self) -> None:
        self.dirty.clear()
        self._within = None

    def _clock(self) -> float:
        return time.monotonic()

    def _left(self) -> float:
        """Seconds until a making is due: the marks' time, or with none `HEADS_IDLE_EVERY`, from the last one."""
        within = (self._within or HEADS_EVERY) if self.dirty.is_set() else HEADS_IDLE_EVERY
        return self._at + within - self._clock()

    async def _wait(self, woken: asyncio.Event, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(woken.wait(), seconds)

    async def _until_due(self) -> None:
        """Return once a making is due for a full stream; with none open nothing is, and marks are dropped."""
        while True:
            if not self.full:
                self._unmark()
                await self.dirty.wait()  # a full stream's joining marks
                continue
            if (left := self._left()) <= 0:
                return
            if self.dirty.is_set():
                self._nearer.clear()
                await self._wait(self._nearer, left)
            else:
                await self._wait(self.dirty, left)

    def to_all(self, streams: list[Stream], msg: dict[str, Any]) -> None:
        if streams:
            text = json.dumps(msg)
            for s in streams:
                s.put(text)

    def _send(
        self, s: Stream, base: dict[str, Any], *, card: Card | None = None, making: Making | None = None, always=False
    ) -> None:
        for sid in sorted(s.message(base, self._clock(), card=card, making=making, always=always)):
            self.waiting.put({"event": "redraw", "ids": [sid]})

    def to_cards(self, card: Card) -> None:
        """A record's delta to every full stream, its card on those it differs on."""
        for s in self.full:
            self._send(s, card.event, card=card)

    async def to_full(self, msg: dict[str, Any], *, always: bool, card: Card | None = None) -> None:
        """`msg` (a `card`'s delta, or a `gone`) to every full stream, a making offered to each where one is due:
        `always` (a delta that can move them, a `gone`), else a stream that has had no groups. Otherwise they wait
        for `_flush`."""
        full = self.full
        if not full:
            return
        making = None
        if always or not all(s.sent.has_list for s in full):
            making = await self.heads()
        else:
            self.mark()
        for s in full:
            self._send(s, msg, card=card, making=making, always=always)

    async def to_one(self, s: Stream, msg: dict[str, Any], *, always: bool, card: Card | None = None) -> None:
        """`msg` (a `card`'s delta, or a `gone`) to one full stream, one that joined a live run (TD-4774): a making
        on it when `always`, or where the stream has had none. A mark the groups already carried stays for the
        flush, which owes the other streams."""
        if s.ended:
            return
        making = None
        if always or not s.sent.has_list:
            marked, within = self.dirty.is_set(), self._within
            making = await self.heads()
            if marked:  # at least as soon as it was owed
                self.mark(soon=within == HEADS_EVERY)
        self._send(s, msg, card=card, making=making, always=always)

    def soon(self, key: str, fn: Callable[[], Awaitable[None]], delay: float) -> None:
        """Run `fn` once, `delay` after the first call for `key`, however many calls come meanwhile —
        a burst of events costs one run — beside the steps, held to the run's end (TD-2509, TD-2500). A call
        while `fn` runs runs it once more after, so what that call stands for is not missed. `fn` takes the
        lock itself where it needs it; a failure is logged as an event that could not be drawn and costs only
        that run."""
        phase = self._soon.get(key)
        if phase == "running":
            self._soon[key] = "again"
        elif phase is None:
            self._soon[key] = "waiting"
            self.beside_task(self._soon_run(key, fn, delay))

    async def _soon_run(self, key: str, fn: Callable[[], Awaitable[None]], delay: float) -> None:
        try:
            while True:
                await asyncio.sleep(delay)
                self._soon[key] = "running"
                try:
                    await fn()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 — one read that fails costs that read, as a step's costs its event
                    log.warning("an event could not be drawn: %s", key, exc_info=True)
                if self._soon.get(key) != "again":
                    return
                self._soon[key] = "waiting"
        finally:
            self._soon.pop(key, None)

    async def _flush(self) -> None:
        while True:
            await self._until_due()
            if self._clear is not None:  # before the lock, so no delta waits with it
                await self._clear()
            async with self.lock:
                if self._left() > 0 or not self.full:  # a delta made them meanwhile, or the page went
                    continue
                try:
                    made = await self.heads()
                except Exception:  # noqa: BLE001 — an agent that could not answer: `heads` marked them again
                    continue
                for s in self.full:
                    self._send(s, {"event": "groups"}, making=made)

    def beside_task(self, work: Awaitable[Any]) -> asyncio.Task[Any]:
        """`work` as a task beside the steps, cancelled when the run ends (TD-2500)."""
        t = asyncio.ensure_future(work)
        self._beside.add(t)
        t.add_done_callback(self._beside.discard)
        return t

    def reading_moved(self, ids: set[str] | None) -> None:
        """A reading the steps draw from changed (TD-2500): the groups are marked for the flush, and the records drawn
        from it (`None`, every one) are redrawn by a step each, so none keeps what the last reading drew and a redraw of
        every record holds the lock for one record at a time."""
        self.mark(soon=True)
        if ids is None:
            self.waiting.put({"event": "redraw", "ids": None})  # the step puts one for each record it keeps
        for sid in sorted(ids or ()):
            self.waiting.put({"event": "redraw", "ids": [sid]})

    async def _read(self, c: Any, waiting: Folded, answered: asyncio.Event) -> None:
        """The subscription into `waiting`, never held up by a step (TD-2500). `answered` is set once the home has
        answered the subscribe, which a pushed event also says."""
        try:
            async for ev in c.subscribe(list(self._omit) or None, answered=answered.set):
                answered.set()
                waiting.put(ev)
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # noqa: BLE001 — the step's side raises it, as the loop over it did
            waiting.close(e)
        else:
            waiting.close()

    async def main(self) -> None:
        error: str | None = None
        STREAM.set(self)  # this task's, and the tasks it starts: the readings the steps draw from never wait
        try:
            async with self._open() as c:
                # subscribed before the seed is read, so nothing falls between the two; what is pushed meanwhile
                # waits and is stepped after it (§4.5 *The Sessions page's own time*, TD-4743)
                answered = asyncio.Event()
                reader = asyncio.ensure_future(self._read(c, self.waiting, answered))
                beside: list[asyncio.Task[Any]] = [reader]
                # told of a reading that moves from here on: what it redraws waits for the seed, as a push does
                _RUNS.add(self)
                try:
                    first = asyncio.ensure_future(answered.wait())
                    beside.append(first)
                    await asyncio.wait([reader, first], return_when=asyncio.FIRST_COMPLETED)
                    if not answered.is_set():  # a subscribe that failed, or ended unanswered, ends the run
                        await self.waiting.get()
                        return
                    self.state = await self._seed()
                    self._at = self._clock()  # the load drew the groups: the first joining's making counts from here
                    self._seeded(self)
                    beside.append(asyncio.ensure_future(self._flush()))
                    while (ev := await self.waiting.get()) is not None:
                        async with self.lock:
                            try:
                                await self._step(self, ev)
                            except (AgentUnavailable, ConnectionError):
                                raise
                            except Exception:  # noqa: BLE001 — one event that fails to draw costs that event,
                                # never every page: before the fan-out it cost one page its stream
                                log.warning("an event could not be drawn: %s", ev.get("event"), exc_info=True)
                        # a step that awaits only cached readings never yields, nor does a `get` with events
                        # waiting: yield between steps, so a backlog or a redraw of every record never holds
                        # the UI's loop, its terminals among it, for the whole of it (TD-2500)
                        await asyncio.sleep(0)
                finally:
                    _RUNS.discard(self)
                    beside += self._beside
                    for t in beside:
                        t.cancel()
                    await asyncio.gather(*beside, return_exceptions=True)
        except asyncio.CancelledError:
            raise
        except (AgentUnavailable, ConnectionError):
            pass
        except Exception:  # noqa: BLE001 — every page is told, and reconnects
            log.warning("the events stream failed", exc_info=True)
            error = FAILED
        finally:
            for s in self.streams:
                s.end(error)


class Fanout:
    """The UI process's one subscription, run while any page's stream is connected."""

    def __init__(
        self,
        open_client: Callable[[], Any],
        seed: Callable[[], Awaitable[Any]],
        step: Step,
        regroup: Callable[[Any], Awaitable[Making | dict[str, Any]]],
        omit: tuple[str, ...] = (),
        clear: Callable[[], Awaitable[None]] | None = None,
        seeded: Callable[[Run], None] | None = None,
    ) -> None:
        self._parts = (open_client, seed, step, regroup, omit, clear, seeded)
        self.run: Run | None = None

    def join(self, s: Stream) -> None:
        run = self.run
        if run is None or run.task is None or run.task.done():
            run = self.run = Run(*self._parts)
            run.streams.append(s)
            run.task = asyncio.ensure_future(self._main(run))
        else:
            if run.expiry is not None:  # taken over within its minute
                run.expiry.cancel()
                run.expiry = None
            run.streams.append(s)
            if run.state is not None:  # seeded: no new subscription's first records put right what moved (TD-4774)
                run.waiting.put({"event": "join", "stream": s})
        if not s.light:  # a full stream's joining: its groups within `HEADS_EVERY` (TD-4810)
            run.mark(soon=True)

    async def _main(self, run: Run) -> None:
        try:
            await run.main()
        finally:
            if run.expiry is not None:  # the subscription ended within the minute
                run.expiry.cancel()
                run.expiry = None
            if self.run is run:
                self.run = None

    def leave(self, s: Stream) -> None:
        run = self.run
        if run is None or s not in run.streams:
            return
        run.streams.remove(s)
        if run.streams:
            return
        if run.keeps():
            run.expiry = asyncio.get_running_loop().call_later(KEEP_RUN, self._end, run)
        else:
            self._end(run)

    def _end(self, run: Run) -> None:
        if self.run is run:
            self.run = None
        if run.expiry is not None:
            run.expiry.cancel()
            run.expiry = None
        if run.task is not None:
            run.task.cancel()

    async def close(self) -> None:
        """The UI's shutdown: a kept run ends at once."""
        if (run := self.run) is None:
            return
        self._end(run)
        if run.task is not None:
            await asyncio.gather(run.task, return_exceptions=True)
