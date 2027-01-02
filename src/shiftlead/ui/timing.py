"""Where a page's time goes (design §4.5 *Page loads*, *Measured on every load*; TD-881): each page route
answers a `Server-Timing` header — each RPC by name, the person inbox, the board and ledger reads, the
render, the total — and the last `KEPT` per route are kept here, in memory, never on disk.

A request's steps live in a context variable the page middleware sets (`begin`), so every `step` the
request runs — on the loop or on a worker thread `asyncio.to_thread` started, which copies the context —
adds to its own request's figures, and one outside any page request (the counts keeper, the events
stream) adds to nothing.

A press is timed the same way (§4.5 *Responsiveness*, *How it is known*; TD-3191): every route a page's press
sends — any method but GET — answers `Server-Timing`, kept under `<METHOD> <its route>` (`press_key`), and the
page's own figures for the press, sent to `POST /api/timing`, are kept here by control (`PRESSES`, the last
`KEPT`) and appended to `press-timings.jsonl` in the home (`press_file`), trimmed back to its last `FILE_KEPT`
lines once it passes `FILE_KEPT + FILE_SLACK`, and read back on the first press or read after a restart. For the
routes in `LINED` (§4.5 *A send's own time*, TD-4790) the server's own figures go into that file too, a line each,
`{at, route, ms}` (`keep_route`): it names no `control`, so nothing that reads a press's figures counts it.

The UI's builds of the rows a page draws (§4.4 *The rows a page draws*, TD-3217) are timed in a file of their own,
`rows-timings.jsonl` (`rows_file`, `keep_build`), its last `ROWS_KEPT` lines kept: a build runs every minute whatever
moved, and more often on a busy home, so in the press file its lines would push the person's presses out of the week
the smoke reads.

Every page route and press route also answers **`lag`** (§4.5 *Responsiveness*, *The Inbox's own time*; TD-3261):
how long, while the request ran, the UI's loop could run nothing. One sampler on the loop (`LoopLag`, started by the
timing middleware's first request) asks to wake every `LAG_EVERY` and notes how late each wake came; a request's `lag`
is the sum of the lateness past `LAG_FLOOR` of the wakes that came within its span, and of the wake overdue at its end.
It is wall time shared with the steps, said beside them and never added to them or taken from `total`."""

from __future__ import annotations

import asyncio
import functools
import gc
import json
import logging
import math
import re
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Generator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("uvicorn.error")  # the logger uvicorn already shows on the console

KEPT = 20  # the last loads kept per route
# The page routes, each with the key its loads are kept under (§4.5 *Page loads*): a fragment (`part=1`)
# is kept apart, so a page's poll does not push its loads out of the twenty.
PAGE_ROUTES = (
    (re.compile(r"/"), "/"),
    (re.compile(r"/inbox"), "/inbox"),
    (re.compile(r"/queue"), "/queue"),
    (re.compile(r"/settings"), "/settings"),
    (re.compile(r"/spend"), "/spend"),
    (re.compile(r"/repo/[^/]+"), "/repo/{name}"),
    (re.compile(r"/transcript/[^/]+"), "/transcript/{sid}"),
    (re.compile(r"/card/.+"), "/card/{cid}"),  # a card's page; its id, decoded, may hold a slash (TD-3250)
    (re.compile(r"/api/fold"), "/api/fold"),  # a Queue card's fold, read on its first open (TD-891)
    # the Focus Inbox panel's read, its **Sent** card's (`sent=1`) kept apart (TD-3917)
    (re.compile(r"/api/sessions/[^/]+/inbox"), "/api/sessions/{sid}/inbox"),
    # the Inbox's poll and the top bar's counts read (`counts=1`, kept apart as a fragment is): each names its
    # `sections` and `cards` (§4.5 *The Inbox's own time*, TD-3261)
    (re.compile(r"/api/person/inbox"), "/api/person/inbox"),
)

FILE = "press-timings.jsonl"  # in the home: a press's figures, one JSON line each (TD-3191)
FILE_KEPT = 5000  # the press file's lines kept
FILE_SLACK = 500  # lines past FILE_KEPT before it is cut back, so a press does not rewrite it each time
FIGURES = ("mark_ms", "answer_ms", "end_ms")  # the press to its mark, to its answer, to its operation's end
ROWS_FILE = "rows-timings.jsonl"  # in the home: the rows' builds, a `rows` line each, apart from the presses
ROWS_KEPT = 20_000  # the rows file's lines kept: two weeks of a build a minute
UNTIMED = {"/api/timing"}  # the figures' own beacon and read: no press
LINED = {"POST /api/sessions/{sid}/send"}  # the press routes whose server figures are kept in the press file
LAG_EVERY = 0.020  # seconds between the loop sampler's wakes (TD-3261)
LAG_FLOOR = 0.005  # a wake's lateness up to this is the loop's ordinary jitter, never `lag`
LAG_KEPT = 4096  # the late wakes kept: over a minute of a loop late at every wake

_STEPS: ContextVar[dict[str, Any] | None] = ContextVar("server_timing", default=None)
RECENT: dict[str, deque[dict[str, float]]] = {}
PRESSES: dict[str, deque[dict[str, Any]]] = {}  # by control, the last KEPT presses' figures (TD-3191)
_FILE_LOCK = threading.Lock()
_LOADED: dict[str, int] = {}  # the press file read back, by path: its line count since


def route_key(path: str, part: bool = False, counts: bool = False, sent: bool = False) -> str | None:
    """The key a page route's loads are kept under, or None for a path that is no page."""
    for pattern, key in PAGE_ROUTES:
        if pattern.fullmatch(path):
            return f"{key}?part=1" if part else f"{key}?counts=1" if counts else f"{key}?sent=1" if sent else key
    return None


class LoopLag:
    """The UI loop's sampler (TD-3261): a task that asks to wake every `LAG_EVERY` and keeps each wake that came
    more than `LAG_FLOOR` late, `(when, how late)` on the monotonic clock. One per process, on the loop that
    started it; a new loop (a test's client) starts its own."""

    def __init__(self) -> None:
        self.wakes: deque[tuple[float, float]] = deque(maxlen=LAG_KEPT)
        self.due: float | None = None  # when the wake asked for now is due
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def ensure(self) -> None:
        """Start the sampler on the running loop unless it runs there already."""
        loop = asyncio.get_running_loop()
        if self._task is not None and self._loop is loop and not self._task.done():
            return
        self._loop, self.due = loop, None
        self._task = loop.create_task(self._run())

    async def _run(self) -> None:
        while True:
            self.due = time.monotonic() + LAG_EVERY
            await asyncio.sleep(LAG_EVERY)
            now = time.monotonic()
            if now - self.due > LAG_FLOOR:
                self.wakes.append((now, now - self.due))

    def since(self, t0: float, now: float | None = None) -> float:
        """Milliseconds of lag from `t0` to `now`: the lateness past `LAG_FLOOR` of each wake that came between
        them, and of the wake still overdue at `now` (a request that blocked the loop ends before the sampler
        wakes); each counted only from `t0`, so a wait that began before the request is not all its own."""
        now = time.monotonic() if now is None else now
        late = sum(min(d - LAG_FLOOR, at - t0) for at, d in self.wakes if t0 <= at <= now and d > LAG_FLOOR)
        if self.due is not None and now - self.due > LAG_FLOOR:
            late += max(0.0, min(now - self.due - LAG_FLOOR, now - t0))
        return late * 1000


LAG = LoopLag()


def begin(lag: bool = False) -> dict[str, Any]:
    """A request's figures, set for everything it runs: `{"ms": {name: ms}, "open": set()}`; a page's or a press's
    (`lag`) also holds when it began, for its `lag`, the sampler started if it is not running."""
    steps: dict[str, Any] = {"ms": {}, "open": set()}
    if lag:
        LAG.ensure()
        steps["t0"] = time.monotonic()
    _STEPS.set(steps)
    return steps


@contextmanager
def step(name: str, nests: bool = True) -> Iterator[None]:
    """Time the block under `name`, summed per name. A step that `nests` and runs inside another of its
    name (the board read inside the state rows' own) is counted once, by the outer; an RPC does not nest,
    so two of one name gathered at once are both counted."""
    steps = _STEPS.get()
    if steps is None or (nests and name in steps["open"]):
        yield
        return
    if nests:
        steps["open"].add(name)
    t0 = time.perf_counter()
    try:
        yield
    finally:
        if nests:
            steps["open"].discard(name)
        steps["ms"][name] = steps["ms"].get(name, 0.0) + (time.perf_counter() - t0) * 1000


def timed(name: str) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
    """An async reading timed as the step `name` (`step`)."""

    def wrap(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(fn)
        async def run(*a: Any, **k: Any) -> Any:
            with step(name):
                return await fn(*a, **k)

        return run

    return wrap


class Work:
    """What one build of the rows costs, told from what it waits for (design §4.4 *What a build costs*, TD-3463), in
    milliseconds: `cpu`, the CPU time of the build's own steps on the loop (`Stepped`) and of its calls on worker
    threads (`off`), the decoding of the host agent's answers left out as its wait is (`read`); `gc`, the garbage
    collections that ran on those threads meanwhile, which `cpu` counts too; `parts`, each named part's wall time
    less its waits for the host agent's answers (`part`); `waited`, the time the build waited for those answers: the
    wait for the reads it asks together, plus each later call's own; `reads`, each call's own wait, which for those
    asked together overlap, so they do not sum to `waited`. Wall time past `waited` and `cpu` is waiting too: for the
    interpreter, the loop or a core."""

    def __init__(self) -> None:
        self.cpu = self.read = self.gc = self.waited = 0.0
        self.parts: dict[str, float] = {}
        self.reads: dict[str, float] = {}
        self.began = 0.0  # when the collection under way began

    def spent(self, seconds: float) -> None:
        self.cpu += seconds * 1000

    def decoded(self, seconds: float) -> None:
        self.read += seconds * 1000


_WORK: ContextVar[Work | None] = ContextVar("rows_work", default=None)


def _collected(phase: str, _info: dict[str, int]) -> None:
    """`gc.callbacks`' call, on the thread that collects: counted to the build whose context it runs in, if any."""
    if (work := _WORK.get()) is None:
        return
    if phase == "start":
        work.began = time.perf_counter()
    elif work.began:
        work.gc, work.began = work.gc + (time.perf_counter() - work.began) * 1000, 0.0


def work_begin() -> Work:
    """A build's figures, set for everything it runs in its context, its worker threads' calls among them."""
    if _collected not in gc.callbacks:
        gc.callbacks.append(_collected)
    work = Work()
    _WORK.set(work)
    return work


def work_now() -> Work | None:
    return _WORK.get()


class Stepped:
    """`coro` awaited, the CPU time of each of its steps on the loop given to `spent`: what it waits for between two
    steps, and what the loop runs meanwhile, is not its own."""

    def __init__(self, coro: Awaitable[Any], spent: Callable[[float], None]) -> None:
        self._coro, self._spent = coro, spent

    def __await__(self) -> Generator[Any, Any, Any]:
        it: Any = self._coro.__await__()
        sent: Any = None
        raised: BaseException | None = None
        while True:
            t0 = time.thread_time()
            try:
                waits = it.send(sent) if raised is None else it.throw(raised)
            except StopIteration as e:
                return e.value
            finally:
                self._spent(time.thread_time() - t0)
            sent = raised = None
            try:
                sent = yield waits
            except BaseException as e:  # noqa: BLE001 — a cancel or a close, handed on to the coroutine
                raised = e


async def off(fn: Callable[..., Any], *a: Any, **k: Any) -> Any:
    """`asyncio.to_thread`, the call's CPU time counted to the build it is part of; outside one, `to_thread` alone."""
    if (work := _WORK.get()) is None:
        return await asyncio.to_thread(fn, *a, **k)

    def run() -> Any:
        t0 = time.thread_time()
        try:
            return fn(*a, **k)
        finally:
            work.spent(time.thread_time() - t0)

    return await asyncio.to_thread(run)


@contextmanager
def part(name: str) -> Iterator[None]:
    """The block's wall time less its waits for the host agent's answers, counted to the build's part `name`; nothing
    outside a build."""
    if (work := _WORK.get()) is None:
        yield
        return
    t0, waited = time.perf_counter(), work.waited
    try:
        yield
    finally:
        took = (time.perf_counter() - t0) * 1000 - (work.waited - waited)
        work.parts[name] = work.parts.get(name, 0.0) + took


def finish(steps: dict[str, Any], key: str, total_ms: float) -> str:
    """The request's `Server-Timing` value, its steps in the order first run, its `lag` after them and
    `total` last; the load kept under `key`, the oldest past `KEPT` dropped."""
    lag = {"lag": LAG.since(steps["t0"])} if "t0" in steps else {}
    got = {**steps["ms"], **lag, "total": total_ms}
    RECENT.setdefault(key, deque(maxlen=KEPT)).append({k: round(v, 1) for k, v in got.items()})
    return ", ".join(f"{name};dur={ms:.1f}" for name, ms in got.items())


def press_key(method: str, route: Any, params: dict[str, Any]) -> str | None:
    """The key a press route's answers are kept under: `<METHOD> <route>`, its `{action}` or `{verb}` written in
    (the session route's kill and the person route's board are each a control of their own), or None for a GET,
    a path no route matched or matched for another method (a 405), and the figures' own routes."""
    path = getattr(route, "path", None)
    if method == "GET" or method not in (getattr(route, "methods", None) or ()) or not isinstance(path, str):
        return None
    if path in UNTIMED:
        return None
    for name in ("action", "verb"):
        if name in params:
            path = path.replace(f"{{{name}}}", str(params[name]))
    return f"{method} {path}"


def press_file(home: Path) -> Path:
    return home / FILE


def rows_file(home: Path) -> Path:
    return home / ROWS_FILE


def _figure(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or not 0 <= v <= 86_400_000:
        raise ValueError(f"a figure must be milliseconds from 0 to a day, not {v!r}")
    return round(float(v), 1)


def press_record(body: Any, now: datetime | None = None) -> dict[str, Any]:
    """The kept form of a press's figures as the page sent them: its control (its §4.5a wire name), the page it
    was pressed on, whether it was answered or refused, and each figure in ms — `answer_ms` required, the
    others null where the page had none. Anything else is a `ValueError`."""
    if not isinstance(body, dict):
        raise ValueError("a press's figures are a JSON object")
    control, page = body.get("control"), body.get("page") or ""
    if not isinstance(control, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", control):
        raise ValueError("a press names its control by its wire name")
    if not isinstance(page, str) or len(page) > 200:
        raise ValueError("a press's page is its path")
    figs = {k: _figure(body.get(k)) for k in FIGURES}
    if figs["answer_ms"] is None:
        raise ValueError("a press has its answer's figure")
    at = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    return {"at": at, "control": control, "page": page, "ok": body.get("ok") is not False, **figs}


def _load(path: Path) -> None:
    """The press file read back into `PRESSES` once per path (a restart's first press or read), under the lock."""
    key = str(path)
    if key in _LOADED:
        return
    n = 0
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                n += 1
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and isinstance(rec.get("control"), str):
                    PRESSES.setdefault(rec["control"], deque(maxlen=KEPT)).append(rec)
    except FileNotFoundError:
        pass
    _LOADED[key] = n


def keep_press(home: Path, rec: dict[str, Any]) -> None:
    """A press's record kept: in memory by control and appended to the home's press file, cut back to its last
    `FILE_KEPT` lines once it passes `FILE_KEPT + FILE_SLACK`. Blocking: run it off the loop."""
    path = press_file(home)
    with _FILE_LOCK:
        _load(path)
        PRESSES.setdefault(rec["control"], deque(maxlen=KEPT)).append(rec)
        _append(path, rec, FILE_KEPT)


def keep_route(home: Path, route: str, ms: dict[str, float], now: datetime | None = None) -> None:
    """A press route's server figures kept: `{at, route, ms}` appended to the press file, trimmed with the presses
    (§4.5 *A send's own time*, TD-4790). A file that cannot be written is logged and the line lost, as the press is
    answered by then. Blocking: run it off the loop."""
    path = press_file(home)
    rec = {"at": (now or datetime.now(UTC)).isoformat(timespec="seconds"), "route": route, "ms": ms}
    try:
        with _FILE_LOCK:
            _load(path)
            _append(path, rec, FILE_KEPT)
    except OSError:
        log.warning("the press file %s: %s's figures were not kept", path, route, exc_info=True)


def keep_build(home: Path, rec: dict[str, Any]) -> None:
    """A build of the rows' time kept: appended to the home's rows file (`rows_file`), never the press file, cut back
    to its last `ROWS_KEPT` lines once it passes them by a tenth. Blocking: run it off the loop."""
    path = rows_file(home)
    with _FILE_LOCK:
        if str(path) not in _LOADED:
            try:
                with path.open("rb") as fh:
                    _LOADED[str(path)] = sum(1 for _ in fh)
            except FileNotFoundError:
                _LOADED[str(path)] = 0
        _append(path, rec, ROWS_KEPT)


def _append(path: Path, rec: dict[str, Any], kept: int) -> None:
    """`rec` appended to `path` as a JSON line, the file cut back to its last `kept` lines once it passes them by
    `FILE_SLACK` or a tenth, whichever is more. Under the lock, its line count in `_LOADED`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
    _LOADED[str(path)] += 1
    if _LOADED[str(path)] > kept + max(FILE_SLACK, kept // 10):
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)[-kept:]
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(lines), encoding="utf-8")
        tmp.replace(path)
        _LOADED[str(path)] = len(lines)


def readings(home: Path) -> dict[str, Any]:
    """`GET /api/timing`'s answer: the page loads' and press routes' `Server-Timing` by route, and the presses'
    figures by control, the press file read back first. Blocking: run it off the loop."""
    with _FILE_LOCK:
        _load(press_file(home))
        presses = {k: list(v) for k, v in PRESSES.items()}
    return {"routes": {k: list(v) for k, v in RECENT.items()}, "presses": presses}
