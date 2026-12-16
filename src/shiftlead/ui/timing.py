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
lines once it passes `FILE_KEPT + FILE_SLACK`, and read back on the first press or read after a restart.

The UI's builds of the rows a page draws (§4.4 *The rows a page draws*, TD-3217) are timed in a file of their own,
`rows-timings.jsonl` (`rows_file`, `keep_build`), its last `ROWS_KEPT` lines kept: a build runs every minute whatever
moved, and more often on a busy home, so in the press file its lines would push the person's presses out of the week
the smoke reads."""

from __future__ import annotations

import functools
import json
import math
import re
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
)

FILE = "press-timings.jsonl"  # in the home: a press's figures, one JSON line each (TD-3191)
FILE_KEPT = 5000  # the press file's lines kept
FILE_SLACK = 500  # lines past FILE_KEPT before it is cut back, so a press does not rewrite it each time
FIGURES = ("mark_ms", "answer_ms", "end_ms")  # the press to its mark, to its answer, to its operation's end
ROWS_FILE = "rows-timings.jsonl"  # in the home: the rows' builds, a `rows` line each, apart from the presses
ROWS_KEPT = 20_000  # the rows file's lines kept: two weeks of a build a minute
UNTIMED = {"/api/timing"}  # the figures' own beacon and read: no press

_STEPS: ContextVar[dict[str, Any] | None] = ContextVar("server_timing", default=None)
RECENT: dict[str, deque[dict[str, float]]] = {}
PRESSES: dict[str, deque[dict[str, Any]]] = {}  # by control, the last KEPT presses' figures (TD-3191)
_FILE_LOCK = threading.Lock()
_LOADED: dict[str, int] = {}  # the press file read back, by path: its line count since


def route_key(path: str, part: bool = False) -> str | None:
    """The key a page route's loads are kept under, or None for a path that is no page."""
    for pattern, key in PAGE_ROUTES:
        if pattern.fullmatch(path):
            return f"{key}?part=1" if part else key
    return None


def begin() -> dict[str, Any]:
    """A request's figures, set for everything it runs: `{"ms": {name: ms}, "open": set()}`."""
    steps: dict[str, Any] = {"ms": {}, "open": set()}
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


def finish(steps: dict[str, Any], key: str, total_ms: float) -> str:
    """The request's `Server-Timing` value, its steps in the order first run and `total` last; the load
    kept under `key`, the oldest past `KEPT` dropped."""
    got = {**steps["ms"], "total": total_ms}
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
