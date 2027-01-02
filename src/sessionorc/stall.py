"""What an event loop that stops answering was doing (TD-2507, TD-3071): while it runs, the loop stamps the time at
each beat, and a daemon thread of the watch's own reads the stamp. Where it is `LATE` seconds old, the thread writes
every thread's stack once to stderr, the service's journal, whatever holds the interpreter, and again only once the loop
has beaten since. The stacks are read from inside the interpreter (`sys._current_frames`), under its lock, so no frame
is read while it changes: the C library's timer (`faulthandler.dump_traceback_later`) that did this before wrote them
from outside it while the threads ran, and crashed the UI (TD-3071). A loop stuck in C code that holds the lock gets no
stacks.

A loop late by a second or two never goes `LATE` without a beat, so the watch says what it spends on such a beat too
(TD-3102): once a beat is `SLOW` late and the loop has not beaten since, the thread writes the loop thread's stack
alone, at most once every `SAMPLE_EVERY` (a stall may be preceded by its own slow beat's stack, since a stall is slow
first, and is never followed by one); and `spent` keeps the loop's account over the last hour, each section's count, the
seconds the loop thread spent running its own steps (`timed`: never the awaits in which other work ran, and never a
section timed inside it) and its longest, beside the late beats; work a timed section starts as tasks of its own is in
no section, and there is no total. Beside them `beat` reads what the loop's thread and the process's other threads
computed (TD-4436), and `threaded` says which of the host agent's jobs took the others' part (TD-4489). What is told
of the account is `pick`'s: the busiest calls and tick steps, the others added together. A section of `COMPUTING` tells
what its longest count computed and collected, each count of it of `SLOW` or more is logged as it ends, and `watched`
has `gc.callbacks` time the collections (TD-4970). `beat` writes the account to
the log once an hour (the host agent's logging takes it) and the host agent serves it as its `host` reading's `loop`
(design §4.4 *A loop that is late says what it spends*).
Nothing else is changed."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import gc
import logging
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable, Coroutine, Generator
from statistics import median
from typing import Any

log = logging.getLogger("shiftlead.stall")

BEAT = 0.5  # seconds between two beats, and between two reads of the stamp
LATE = 5.0  # seconds without a beat before the stacks are written
SLOW = 1.0  # seconds late at which a beat is logged, and the loop thread's stack written
SAMPLE_EVERY = 300.0  # seconds between two writes of the loop thread's stack for a slow beat
WINDOW = 3600.0  # seconds of the loop's account kept and told
BUCKET = 60.0  # seconds per bucket of the account
TELL_EVERY = 3600.0  # seconds between two writes of the account to the log
LOOP_KEPT = 10.0  # seconds the `host` reading's `loop` is kept before it is made again (TD-4436)
KINDS = ("call", "tick")  # the sections told by the `PICKED` busiest, `<kind> · <name>` (TD-4436)
PICKED = 5
JOBS = ("stage", "repos", "transcripts", "seat file", "sweep")  # the threads' jobs told by name (TD-4489)
REST = "the rest"  # what the other threads computed beside `JOBS`
# the sections that tell, beside their longest count, that count's own processor seconds (TD-4640, TD-4970): how much of
# a long count by the clock was the thread's own work, the rest waiting (swap, load, the disk, the interpreter other
# threads hold), and how much of the work was garbage collection; and each of whose counts of `SLOW` or more is logged;
# design §4.4 *The bound, and how it is read* says what is judged on it
COMPUTING = ("queue",)

# who a push is made for (TD-3102): `hook` in a hook's call, `tick` in the tick, else `call`
BY: contextvars.ContextVar[str] = contextvars.ContextVar("stall_by", default="call")


def loop_stack(late: float, ident: int) -> str:
    """The loop thread's stack alone, most recent call last, under a line that says how late the loop is; "" where
    that thread is gone."""
    frame = sys._current_frames().get(ident)
    if frame is None:
        return ""
    head = f"Slow: the event loop is {late:.1f} s late; its thread's stack follows, most recent call last:\n"
    return head + "".join(traceback.format_stack(frame))


def stacks(late: float, skip: int | None = None) -> str:
    """Every thread's stack but `skip`'s, most recent call last, under a line that says how late the loop is."""
    names = {t.ident: t.name for t in threading.enumerate()}
    out = [f"Stall: the event loop has not beaten for {late:.1f} s; every thread's stack follows.\n"]
    for ident, frame in sys._current_frames().items():
        if ident == skip:
            continue
        out.append(f"\nThread {names.get(ident, '?')} ({ident:#x}), most recent call last:\n")
        out.extend(traceback.format_stack(frame))
    return "".join(out)


class Watch:
    """One loop's stamp, and the thread that reads it."""

    def __init__(self) -> None:
        self.last = time.monotonic()  # the loop's last beat; a float's assignment is atomic under the lock
        self.ident: int | None = None  # the loop's thread, set by its first beat
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def stamp(self) -> None:
        self.ident = threading.get_ident()
        self.last = time.monotonic()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="stall-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(BEAT, 0.1) * 4)

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        written: float | None = None  # the stamp whose stall was written: once per stall
        sampled: float | None = None  # the stamp whose slow beat had its loop's stack written
        sampled_at = -SAMPLE_EVERY  # when, by the monotonic clock
        while not self._stop.wait(BEAT):
            last = self.last
            now = time.monotonic()
            age = now - last
            if age >= LATE:
                if written == last:
                    continue
                written = sampled = last  # every stack holds the loop's: no sample after it (one may precede it)
                self._write(stacks(age, skip=threading.get_ident()))
            elif (
                age - BEAT >= SLOW  # the beat stamped at `last` was due `BEAT` after it
                and sampled != last
                and now - sampled_at >= SAMPLE_EVERY
                and self.ident is not None
            ):
                sampled, sampled_at = last, now
                self._write(loop_stack(age - BEAT, self.ident))

    @staticmethod
    def _write(text: str) -> None:
        if not text:
            return
        try:
            err = sys.__stderr__
            err.write(text)
            err.flush()
        except Exception:  # noqa: BLE001 — a stderr that will not take it: the watch goes on, the service too
            log.exception("the stall watch could not write the stacks")


class Spent:
    """The loop's account over the last `WINDOW` (TD-3102), in `BUCKET`-wide buckets: per section its count, the
    seconds the loop thread ran its code and its longest, and that longest count's processor seconds and the part of
    them that was garbage collection (told for the sections of `COMPUTING`); the late beats' count and latest; and the
    full collections. Written and read on the loop's thread alone, but for `job`, `ledger_read` and `full_collection`,
    which any thread calls."""

    def __init__(self, clock: Any = time.monotonic) -> None:
        self._clock = clock
        self.since = clock()
        # bucket -> section -> [count, busy, longest, the longest's computing, the longest's collecting]
        self._buckets: dict[int, dict[str, list[float]]] = {}
        self._passes: dict[int, list[float]] = {}  # bucket -> the Queue reader's passes, the seconds each took
        self._cpu: dict[int, list[float]] = {}  # bucket -> [the loop thread's processor seconds, the others']
        self._jobs: dict[int, dict[str, float]] = {}  # bucket -> a name of `JOBS` -> its threads' processor seconds
        self._jobs_lock = threading.Lock()
        self._ledgers: dict[int, list[float]] = {}  # bucket -> the ledgers' reader's readings; under `_jobs_lock`
        # the full collections, (when each ended, its seconds by the clock): never under a lock, since a collection can
        # begin in a thread that holds one
        self._collections: deque[tuple[float, float]] = deque()

    def _bucket(self) -> dict[str, list[float]]:
        now = int(self._clock() // BUCKET)
        for k in [k for k in self._buckets if k <= now - WINDOW / BUCKET]:
            del self._buckets[k]
        for k in [k for k in self._passes if k <= now - WINDOW / BUCKET]:
            del self._passes[k]
        for k in [k for k in self._cpu if k <= now - WINDOW / BUCKET]:
            del self._cpu[k]
        while self._collections and self._collections[0][0] <= self._clock() - WINDOW:
            self._collections.popleft()
        return self._buckets.setdefault(now, {})

    def add(self, section: str, busy: float, computing: float = 0.0, collecting: float = 0.0) -> None:
        """One count of `section`: `busy` seconds of the clock in the loop's thread, `computing` of them the thread's
        own processor time, `collecting` of those its garbage collections'. One of a section of `COMPUTING` that took
        `SLOW` or more is logged."""
        row = self._bucket().setdefault(section, [0, 0.0, 0.0, 0.0, 0.0])
        row[0] += 1
        row[1] += busy
        if busy >= row[2]:
            row[2:] = busy, computing, collecting
        if section in COMPUTING and busy >= SLOW:
            log.warning(
                "the %s's pass held the loop %.2f s, %.2f s of it computing, %.2f s of that collecting",
                section,
                busy,
                computing,
                collecting,
            )

    def full_collection(self, took: float) -> None:
        """One full garbage collection (generation 2), `took` seconds by the clock; safe from any thread."""
        self._collections.append((self._clock(), took))

    def passed(self, took: float) -> None:
        """One pass of the Queue's reader, `took` seconds of its own (§4.4 *The pass runs in a process of its own*,
        TD-4314): kept each, so the account tells their median and longest."""
        self._bucket()
        self._passes.setdefault(int(self._clock() // BUCKET), []).append(took)

    def _ledgers_now(self) -> list[float]:
        """The current bucket of the ledgers' readings, those past the window dropped. Under `_jobs_lock`."""
        now = int(self._clock() // BUCKET)
        for k in [k for k in self._ledgers if k <= now - WINDOW / BUCKET]:
            del self._ledgers[k]
        return self._ledgers.setdefault(now, [])

    def ledger_read(self, took: float) -> None:
        """One reading of the ledgers' reader, `took` seconds of its own (§4.4 *A ledger is read in a process of its
        own*, TD-4629), told as the Queue's reader's passes are; safe from any thread."""
        with self._jobs_lock:
            self._ledgers_now().append(took)

    def computed(self, loop: float, others: float) -> None:
        """The processor seconds the loop's thread and all the process's other threads took since the last beat
        (§4.4 *What the threads computed is told beside the sections*, TD-4436)."""
        self._bucket()
        row = self._cpu.setdefault(int(self._clock() // BUCKET), [0.0, 0.0])
        row[0] += loop
        row[1] += max(0.0, others)

    def _jobs_now(self) -> dict[str, float]:
        """The current bucket of the jobs, those past the window dropped. Under `_jobs_lock`."""
        now = int(self._clock() // BUCKET)
        for k in [k for k in self._jobs if k <= now - WINDOW / BUCKET]:
            del self._jobs[k]
        return self._jobs.setdefault(now, {})

    def job(self, name: str, busy: float) -> None:
        """`busy` processor seconds a job of `JOBS` took in a thread, counted as it ends; safe from any thread."""
        with self._jobs_lock:
            row = self._jobs_now()
            row[name] = row.get(name, 0.0) + busy

    def late(self, late: float) -> None:
        """A beat `late` seconds late: counted as the section `late`, its seconds how late."""
        self.add("late", late)

    def view(self) -> dict[str, Any]:
        """`{window, late: {n, total, longest}, sections: {name: {n, busy, longest, share}}}`, the window in seconds
        (the uptime while it is under `WINDOW`), `share` the section's busy seconds over the window, and a section of
        `COMPUTING` its longest count's `computing` and `collecting` too, that count's processor seconds and those of
        them its collections took; where a full collection ended in the window, `collections: {n, longest}`, by the
        clock; and, where the
        Queue's reader made a pass in it, `reader: {n, median, longest}`, its own seconds, and where a ledger was read,
        `ledgers`, the same of its readings; and, once two beats have
        read the clocks, `computed: {loop: {busy, share}, others: {busy, share}}`, `share` over the window, so
        `others` can pass 1; and with it `threads: {name: {busy, share}}`, the processor seconds of each of `JOBS`
        and `REST`, `others` less those, never under zero. Every section is here; `pick` chooses what is told."""
        self._bucket()
        window = min(WINDOW, max(self._clock() - self.since, 1e-9))
        rows: dict[str, list[float]] = {}
        for b in self._buckets.values():
            for name, (n, busy, longest, computing, collecting) in b.items():
                r = rows.setdefault(name, [0, 0.0, 0.0, 0.0, 0.0])
                r[0] += n
                r[1] += busy
                if longest >= r[2]:
                    r[2:] = longest, computing, collecting
        late = rows.pop("late", [0, 0.0, 0.0, 0.0, 0.0])
        passes = [took for b in self._passes.values() for took in b]
        out = {
            name: {"n": int(n), "busy": round(busy, 4), "longest": round(longest, 4), "share": busy / window}
            | ({"computing": round(computing, 4), "collecting": round(collecting, 4)} if name in COMPUTING else {})
            for name, (n, busy, longest, computing, collecting) in sorted(rows.items())
        }
        view = {
            "window": round(window, 1),
            "late": {"n": int(late[0]), "total": round(late[1], 2), "longest": round(late[2], 2)},
            "sections": out,
        }
        if full := [took for _, took in self._collections.copy()]:  # a copy: another thread may append
            view["collections"] = {"n": len(full), "longest": round(max(full), 4)}
        if passes:
            view["reader"] = {"n": len(passes), "median": round(median(passes), 4), "longest": round(max(passes), 4)}
        with self._jobs_lock:
            self._ledgers_now()
            reads = [took for b in self._ledgers.values() for took in b]
        if reads:
            view["ledgers"] = {"n": len(reads), "median": round(median(reads), 4), "longest": round(max(reads), 4)}
        if self._cpu:
            view["computed"] = {
                who: {"busy": round(busy, 4), "share": busy / window}
                for who, busy in zip(("loop", "others"), map(sum, zip(*self._cpu.values(), strict=True)), strict=True)
            }
            with self._jobs_lock:
                self._jobs_now()
                jobs = {name: sum(b.get(name, 0.0) for b in self._jobs.values()) for name in JOBS}
            jobs[REST] = max(0.0, view["computed"]["others"]["busy"] - sum(jobs.values()))
            view["threads"] = {name: {"busy": round(busy, 4), "share": busy / window} for name, busy in jobs.items()}
        return view


spent = Spent()


def threaded[**P, R](name: str, fn: Callable[P, R]) -> Callable[P, R]:
    """`fn`, to be handed to a thread, with that thread's own processor time in it added to `spent` under `name`, one
    of `JOBS` (§4.4 *A loop that is late says what it spends*, TD-4489), whether it returns or raises."""

    @functools.wraps(fn)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        began = time.thread_time()
        try:
            return fn(*args, **kwargs)
        finally:
            spent.job(name, time.thread_time() - began)

    return run


def pick(view: dict[str, Any]) -> dict[str, Any]:
    """`view` with the sections that are told (TD-4436): those that are neither a call nor a tick's step, then of each
    of `KINDS` the `PICKED` with the most busy seconds, most first, and the rest of that kind added together as
    `<kind> · the rest`. A `the rest` row already there is left as it is, so a picked view picks to itself."""
    sections = view.get("sections") or {}
    out = {n: r for n, r in sections.items() if not n.startswith(tuple(f"{k} · " for k in KINDS))}
    for kind in KINDS:
        rest = f"{kind} · the rest"
        named = [(n, r) for n, r in sections.items() if n.startswith(f"{kind} · ") and n != rest]
        named.sort(key=lambda row: -float(row[1]["busy"]))
        out |= dict(named[:PICKED])
        if folded := [r for _, r in named[PICKED:]]:
            out[rest] = {
                "n": sum(r["n"] for r in folded),
                "busy": round(sum(r["busy"] for r in folded), 4),
                "longest": max(r["longest"] for r in folded),
                "share": sum(r["share"] for r in folded),
            }
        elif rest in sections:
            out[rest] = sections[rest]
    return view | {"sections": out}


def words(view: dict[str, Any]) -> str:
    """The account in the words the journal's hourly line and `ao status -v`'s `loop:` line use."""
    try:
        mins = max(1, round(float(view["window"]) / 60))
        late = view.get("late") or {}
        n = int(late.get("n") or 0)
        head = f"last {mins} min: {n} late beat{'' if n == 1 else 's'}"
        if n:
            head += f", longest {float(late.get('longest') or 0):.1f} s"
        parts = [head]
        if computed := view.get("computed"):
            parts.append(
                f"computed: loop {100 * float(computed['loop']['share']):.1f}%, "
                f"other threads {100 * float(computed['others']['share']):.1f}%"
            )
        if threads := view.get("threads"):
            told = (f"{name} {100 * float(r['share']):.1f}%" for name, r in threads.items())
            parts.append(f"threads: {', '.join(told)}")
        for name, r in pick(view)["sections"].items():
            own = (
                f"{float(r['computing']):.2f} s of it computing, {float(r['collecting']):.2f} s of that collecting, "
                if "collecting" in r
                else ""
            )
            parts.append(
                f"{name} {float(r['busy']):.1f} s ({100 * float(r['share']):.1f}%, "
                f"longest {float(r['longest']):.2f} s, {own}×{int(r['n'])})"
            )
        if full := view.get("collections"):
            parts.append(f"collections ×{int(full['n'])}, longest {float(full['longest']):.2f} s")
        if reader := view.get("reader"):
            parts.append(
                f"queue reader ×{int(reader['n'])}, median {float(reader['median']):.2f} s, "
                f"longest {float(reader['longest']):.2f} s"
            )
        if ledgers := view.get("ledgers"):
            parts.append(
                f"ledger reader ×{int(ledgers['n'])}, median {float(ledgers['median']):.2f} s, "
                f"longest {float(ledgers['longest']):.2f} s"
            )
        return " · ".join(parts)
    except (KeyError, TypeError, ValueError):
        return "unreadable"


class _Running(threading.local):
    def __init__(self) -> None:
        self.stack: list[_Timed] = []
        self.collected = 0.0  # the processor seconds this thread's garbage collections have taken
        self.collecting_since: tuple[float, float] | None = None  # the one under way: the clock, the processor


_running = _Running()


def _collection(phase: str, info: dict[str, int]) -> None:
    """`gc.callbacks`' call at a collection's start and end, on the thread that collects. It takes no lock."""
    if phase == "start":
        _running.collecting_since = time.perf_counter(), time.thread_time()
    elif (since := _running.collecting_since) is not None:
        _running.collecting_since = None
        _running.collected += time.thread_time() - since[1]
        if info["generation"] == 2:
            spent.full_collection(time.perf_counter() - since[0])


class _Timed:
    """`coro` awaited with the loop thread's time in its own steps counted as `section` (TD-3102): each step of the
    coroutine is timed, by the clock and by the thread's own processor time, less any section timed inside it, which
    counts its own."""

    __slots__ = (
        "_coro",
        "_section",
        "_busy",
        "_inner",
        "_computing",
        "_inner_computing",
        "_collecting",
        "_inner_collecting",
    )

    def __init__(self, section: str, coro: Coroutine[Any, Any, Any]) -> None:
        self._coro, self._section, self._busy, self._inner = coro, section, 0.0, 0.0
        self._computing, self._inner_computing = 0.0, 0.0
        self._collecting, self._inner_collecting = 0.0, 0.0

    def _step(self, send: Any, value: Any) -> Any:
        _running.stack.append(self)
        start, cpu, collected = time.perf_counter(), time.thread_time(), _running.collected
        try:
            return send(value)
        finally:
            computed, took = time.thread_time() - cpu, time.perf_counter() - start
            collected = _running.collected - collected
            _running.stack.pop()
            self._busy += took
            self._computing += computed
            self._collecting += collected
            if _running.stack:
                _running.stack[-1]._inner += took
                _running.stack[-1]._inner_computing += computed
                _running.stack[-1]._inner_collecting += collected

    def __await__(self) -> Generator[Any, Any, Any]:
        coro = self._coro
        send, arg = coro.send, None
        try:
            while True:
                try:
                    out = self._step(send, arg)
                except StopIteration as done:
                    return done.value
                try:
                    arg = yield out
                    send = coro.send
                except GeneratorExit:
                    coro.close()
                    raise
                except BaseException as e:  # noqa: BLE001 — a cancel or an error thrown in goes to the coroutine
                    send, arg = coro.throw, e
        finally:
            busy = max(0.0, self._busy - self._inner)
            computing = max(0.0, self._computing - self._inner_computing)
            spent.add(self._section, busy, computing, max(0.0, self._collecting - self._inner_collecting))


def unwrapped(obj: Any) -> Coroutine[Any, Any, Any] | None:
    """The coroutine a `_Timed.__await__` generator drives, None for anything else: it drives by `send` with a bare
    `yield`, so what awaits it is not on the generator's `gi_yieldfrom` (TD-4436)."""
    if getattr(obj, "gi_code", None) is not _Timed.__await__.__code__ or obj.gi_frame is None:
        return None
    return obj.gi_frame.f_locals.get("coro")


async def timed(section: str, coro: Coroutine[Any, Any, Any]) -> Any:
    """`await timed("tick", self.tick())`: `coro` awaited, its loop time counted as `section` in `spent`; a coroutine
    itself, so a task can run it."""
    return await _Timed(section, coro)


async def beat(watch: Watch) -> None:
    """Stamp `watch` until cancelled, and log a beat that came `SLOW` seconds or more late, with how late: a loop kept
    busy by many short steps never goes `LATE` seconds without one."""
    loop = asyncio.get_running_loop()
    told = loop.time()
    marks: tuple[float, float] | None = None  # the thread's and the process's processor seconds at the last beat
    while True:
        watch.stamp()
        now = time.thread_time(), time.process_time()
        if marks is not None:  # the first beat after a start only sets the marks
            mine = now[0] - marks[0]
            spent.computed(mine, now[1] - marks[1] - mine)
        marks = now
        due = loop.time() + BEAT
        await asyncio.sleep(BEAT)
        if (late := loop.time() - due) >= SLOW:
            log.warning("the event loop was %.1f s late", late)
            spent.late(late)
        if loop.time() - told >= TELL_EVERY:
            told = loop.time()
            log.info("the event loop over the %s", words(spent.view()))


async def watched(serving: Coroutine[Any, Any, Any]) -> Any:
    """`serving` run with its loop watched and the collections timed; the watch's thread ends once it ends, however it
    does. A thread that will not start leaves the loop unwatched, logged, and never ends the service."""
    watch = Watch()
    try:
        watch.start()
    except Exception:  # noqa: BLE001 — no thread: the service runs on unwatched
        log.exception("the stall watch could not be armed: it is off")
    timing = _collection not in gc.callbacks  # once a process, however many loops are watched in it
    if timing:
        gc.callbacks.append(_collection)
    task = asyncio.create_task(beat(watch))
    try:
        return await serving
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):  # the watch never replaces the serving's own end
            await task
        watch.stop()
        if timing:
            gc.callbacks.remove(_collection)
