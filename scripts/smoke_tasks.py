"""The smoke's reading of the Queue's long tasks (design §4.5 *Responsiveness* rule 4, *How the figure is read*;
§6 *This repo's smoke*; TD-4496): `figure` makes it from a Chromium trace's events, `smoke_reads` is the smoke's
browser half's reads, `by_hand` is `scripts/smoke.py --tasks`, and `judge` is what the smoke says of them.

A task is judged by its processor time (`tdur`), not the clock's, since on a busy machine a task's length is partly
its wait for a core. Each page is read in a browser with a profile on disk, since only there does Chromium keep a
script's compiled code, as a person's browser does; a read whose trace does not show `app.js` taken from it judges
nothing. Playwright is imported by `smoke.py`'s child alone: nothing here needs it to load."""

from __future__ import annotations

import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PAGES = (("Queue", "/queue"), ("Queue, needs you", "/queue?filter=needs-you"))
READS = 3  # of each page at a promote, and the fewest a median is judged from
WARM = 3  # unread loads before a page's first read: the code cache is written on the second load, used from the third
WINDOW = 5.0  # seconds after the first paint a promote reads: no unasked re-read is sent before that
HAND_READS = 9  # `--tasks`'
HAND_WINDOW = 10.0  # rule 4's whole window, a re-read that lands counted
BUSY_WAIT = 10.0  # the longest a read waits, past its window, for the main thread to end the task it is in
GONE_BOUND = 10.0  # the longest the profiles' removal waits for a browser still running on them
PROC = Path("/proc")
TASK_MS = 50.0
BUDGET_MS = 300.0
LOAD_PER_CPU = 1.5  # the one-minute load a CPU up to which the figure is judged
# `RunTask` with `tdur`, and `firstPaint`
CATEGORIES = ["-*", "devtools.timeline", "disabled-by-default-devtools.timeline"]
# the wait left, in ms, until `w` ms past the page's first paint (the whole window where it has none to say)
WINDOW_LEFT = """(w) => { const p = performance.getEntriesByType('paint')[0];
  return p ? Math.max(0, p.startTime + w - performance.now()) : w; }"""
STILL_LOADING = "() => !!document.querySelector('[data-rows-loading]')"
NOT_LOADED = "the rows are still loading"
NO_TIMES = "no trace with a first paint and processor times"
NO_TIME = "no time left before the deadline"
FRESH = "app.js compiled afresh"
UNSAID = "the trace says nothing of app.js"
# `--tasks`' pages stay seen, so that a re-read draws as a person's does, and are changed where they would tell the
# home: the stream's `visible` is sent false, the count read goes without `watching`, and every request but a GET is
# answered in the page and never sent. Never Playwright's routing of requests, which turns the browser's cache off
SILENT = """(() => {
  const send = WebSocket.prototype.send;
  WebSocket.prototype.send = function (data) {
    try {
      const m = JSON.parse(data);
      if (m && typeof m === "object" && "visible" in m) data = JSON.stringify({ ...m, visible: false });
    } catch (e) { /* not JSON: it says nothing of being seen */ }
    return send.call(this, data);
  };
  window.__rereads = [];
  const fetched = window.fetch;
  window.fetch = function (input, init) {
    const req = input instanceof Request ? input : null;
    const method = ((init && init.method) || (req && req.method) || "GET").toUpperCase();
    if (method !== "GET") return Promise.resolve(new Response(null, { status: 204 }));
    const url = new URL(req ? req.url : input, location.href);
    url.searchParams.delete("watching");
    const got = fetched.call(window, req ? new Request(url, req) : url.href, init);
    if (!url.searchParams.has("part")) return got;
    return got.then((r) => { window.__rereads.push({ at: performance.now(), status: r.status }); return r; });
  };
  navigator.sendBeacon = () => true;
  const open = XMLHttpRequest.prototype.open, sent = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, ...rest) {
    this.__get = String(method).toUpperCase() === "GET";
    return open.call(this, method, ...rest);
  };
  XMLHttpRequest.prototype.send = function (body) { if (this.__get) return sent.call(this, body); };
  const held = (form) => String(form.method).toLowerCase() === "post";
  addEventListener("submit", (e) => { if (held(e.target)) e.preventDefault(); }, true);
  const submit = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () { if (!held(this)) return submit.call(this); };
})();"""
# the re-reads answered inside the window, as `[status, ...]`
REREADS = """(w) => { const p = performance.getEntriesByType('paint')[0], from = p ? p.startTime : 0;
  return (window.__rereads || []).filter((r) => r.at >= from && r.at <= from + w).map((r) => r.status); }"""


def figure(events: list[dict[str, Any]], window: float = WINDOW) -> dict[str, float] | None:
    """A load's figure from its trace: on the first paint's thread (the page's main thread), the tasks from the one
    that straddles the paint to the window's end, a task that starts inside it counted whole. `ms` adds up the
    processor time of those over `TASK_MS` of it, `largest` is the largest of them (0 where none is), and `clock` adds
    up the clock time of those over `TASK_MS` of that. None where the trace has no first paint, no task there, or a
    task with no `tdur`: a figure from part of them would read low."""
    paints = [e for e in events if e.get("name") == "firstPaint" and isinstance(e.get("ts"), int | float)]
    if not paints:
        return None
    paint = min(paints, key=lambda e: e["ts"])
    main, start = (paint.get("pid"), paint.get("tid")), paint["ts"]
    end = start + window * 1e6
    tasks = [
        e
        for e in events
        if e.get("name") == "RunTask" and e.get("ph") == "X" and (e.get("pid"), e.get("tid")) == main
        if e["ts"] < end and e["ts"] + e.get("dur", 0) > start
    ]
    if not tasks or not all(isinstance(e.get("tdur"), int | float) for e in tasks):
        return None
    counted = [e["tdur"] / 1000 for e in tasks if e["tdur"] / 1000 > TASK_MS]
    clock = sum(e["dur"] / 1000 for e in tasks if e.get("dur", 0) / 1000 > TASK_MS)
    return {"ms": sum(counted), "largest": max(counted, default=0.0), "clock": clock}


def load_now(proc: Path = Path("/proc")) -> float | None:
    """The one-minute load, or None where it cannot be read."""
    try:
        return float((proc / "loadavg").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def cache_of(events: list[dict[str, Any]]) -> bool | None:
    """Whether a load's trace says `app.js` was taken from the profile's code cache: False where it was compiled
    afresh (a rejected cache too), None where the trace has no compile of it."""
    said = []
    for e in events:
        data = (e.get("args") or {}).get("data") if e.get("name") == "v8.compile" else None
        if data and urlsplit(str(data.get("url"))).path.endswith("/static/app.js"):
            said.append(bool(data.get("consumedCacheSize")) and not data.get("cacheRejected"))
    return all(said) if said else None


def read_once(context: Any, url: str, bound: float, window: float, unread: int = 1) -> dict[str, Any]:
    """One read of one page in its context: `unread` loads that are not read (they warm the caches, and the last says
    whether the rows are built), then a load traced to `window` past its first paint and then until the main thread
    answers: the trace holds no event for a task still running as it stops, so the longest would be lost. The figure
    with the `load` as the read started, the re-reads answered in the window and `cached` (`cache_of`), or
    `{not_read: why}`: a browser's fault is never the build's."""
    try:
        for n in range(unread):
            pg = context.new_page()
            try:
                pg.goto(url, wait_until="load", timeout=bound * 1000)
                if n == unread - 1 and pg.evaluate(STILL_LOADING):
                    return {"not_read": NOT_LOADED}
            finally:
                pg.close()
        load = load_now()
        pg = context.new_page()
        try:
            context.browser.start_tracing(page=pg, categories=CATEGORIES)
            try:
                pg.goto(url, wait_until="load", timeout=bound * 1000)
                pg.wait_for_timeout(pg.evaluate(WINDOW_LEFT, window * 1000) + 100)
                pg.wait_for_function("() => true", timeout=BUSY_WAIT * 1000)  # past the task the window ended in
            finally:
                trace = context.browser.stop_tracing()
            if pg.evaluate(STILL_LOADING):
                return {"not_read": NOT_LOADED}
            rereads = pg.evaluate(REREADS, window * 1000)
        finally:
            pg.close()
        events = json.loads(trace).get("traceEvents") or []
        got, cached = figure(events, window), cache_of(events)
    except Exception as e:
        return _not_read(e)
    return {"not_read": NO_TIMES} if got is None else got | {"load": load, "rereads": rereads, "cached": cached}


def _not_read(e: Exception) -> dict[str, str]:
    said = str(e).splitlines()
    return {"not_read": f"{type(e).__name__}: {said[0] if said else ''}"}


def worst(bound: float, window: float = WINDOW, unread: int = 1) -> float:
    """The longest one read may take: its loads at their bound, its window and the wait past it."""
    return (unread + 1) * bound + window + BUSY_WAIT


def reads_bound(bound: float) -> float:
    """The longest the smoke's reads may take, which the browser half's uncut timeout grows by."""
    return len(PAGES) * (worst(bound, unread=WARM) + (READS - 1) * worst(bound))


def _named(folder: Path) -> bool:
    """Whether a process's command line names `folder`, as a browser's does its profile; False where none can be
    read."""
    want = os.fsencode(folder)
    for cmdline in PROC.glob("[0-9]*/cmdline"):
        try:
            if want in cmdline.read_bytes():
                return True
        except OSError:  # it ended between the listing and the read, or is not ours to read
            pass
    return False


@contextmanager
def profiles(root: str | Path | None = None) -> Iterator[Path]:
    """A new folder for a run's browser profiles (in `root`, else the temp directory), removed after the run however
    it ended; what cannot be removed is said. A child that was cut leaves its browser running for a moment, writing to
    its profile, so the removal waits up to `GONE_BOUND` for every process naming the folder to end."""
    folder = Path(tempfile.mkdtemp(prefix="smoke-profiles-", dir=root))
    try:
        yield folder
    finally:
        until = time.monotonic() + GONE_BOUND
        while _named(folder):
            if time.monotonic() >= until:
                print(f"left behind: {folder}: a process still names it after {GONE_BOUND:g} s", file=sys.stderr)
                break
            time.sleep(0.1)
        shutil.rmtree(folder, onexc=lambda _f, path, e: print(f"left behind: {path}: {e}", file=sys.stderr))


class _Pages:
    """A browser a page, each with a profile of its own under `folder`, `init` run in it before the page's own
    scripts; a page's first read follows `WARM` unread loads."""

    def __init__(self, chromium: Any, folder: Path, init: str):
        self.chromium, self.folder, self.init = chromium, folder, init
        self.contexts: dict[str, Any] = {}
        self.warm: set[str] = set()

    def unread(self, route: str) -> int:
        return 1 if route in self.warm else WARM

    def read(self, base: str, route: str, bound: float, window: float) -> dict[str, Any]:
        try:
            if route not in self.contexts:
                profile = self.folder / str(len(self.contexts))
                context = self.chromium.launch_persistent_context(profile, service_workers="block")
                context.add_init_script(self.init)
                self.contexts[route] = context
        except Exception as e:  # a browser that does not start, or was lost in the other page's read
            return _not_read(e)
        got = read_once(self.contexts[route], base + route, bound, window, self.unread(route))
        if "ms" in got or got["not_read"] in (NOT_LOADED, NO_TIMES):  # its unread loads were all made
            self.warm.add(route)
        return got

    def close(self) -> None:
        for route, context in self.contexts.items():
            try:
                context.close()
            except Exception as e:
                print(f"the browser of {route} did not close: {_not_read(e)['not_read']}", file=sys.stderr)


def smoke_reads(
    chromium: Any, base: str, bound: float, end: float, init: str, root: str | Path | None = None
) -> None:
    """The smoke's reads, a JSON line each as it is made: `READS` of each page, the two in turn, a browser and a
    profile a page (`profiles(root)`). No read starts that could end past `end` (`time.monotonic`)."""
    print(json.dumps({"reading_tasks": True}), flush=True)
    with profiles(root) as folder:
        pages = _Pages(chromium, folder, init)
        try:
            for _ in range(READS):
                for name, route in PAGES:
                    if time.monotonic() + worst(bound, unread=pages.unread(route)) > end:
                        got: dict[str, Any] = {"not_read": NO_TIME}
                    else:
                        got = pages.read(base, route, bound, WINDOW)
                    print(json.dumps({"tasks": name, "route": route} | got), flush=True)
        finally:
            pages.close()


def _figures(reads: list[dict[str, Any]]) -> str:
    """A page's reads as one: the median by processor time and by the clock, the largest task of any, and the median
    of their loads."""
    ms, clock = (statistics.median(r[k] for r in reads) for k in ("ms", "clock"))
    largest = max(r["largest"] for r in reads)
    return f"{ms:.0f} ms of processor time ({clock:.0f} by the clock), largest {largest:.0f}"


def _load_of(reads: list[dict[str, Any]]) -> float | None:
    loads = [r["load"] for r in reads if isinstance(r.get("load"), int | float)]
    return statistics.median(loads) if loads else None


def _said_load(load: float | None, cpus: int | None) -> str:
    if load is None:
        return "load unknown"
    return f"load {load:.1f}" + (f" on {cpus} CPUs" if cpus else "")


def _uncached(read: dict[str, Any]) -> str | None:
    """Why a read judges nothing, None where `app.js` came from the cache."""
    if read.get("cached"):
        return None
    return FRESH if read.get("cached") is False else UNSAID


def judge(rows: list[dict[str, Any]], cpus: int | None) -> tuple[list[str], list[str]]:
    """What the smoke says of the browser half's read rows: `(a log line a page, the note's lines)`. A page is judged
    from `READS` figures of loads that took `app.js` from the cache, at a median load of up to `LOAD_PER_CPU` a CPU;
    over `BUDGET_MS` there is a line for the note, which fails nothing."""
    lines, note = [], []
    for name, route in PAGES:
        mine = [r for r in rows if r.get("tasks") and r.get("route") == route]
        reads = [r for r in mine if "ms" in r and not _uncached(r)]
        head = f"tasks {name} {route} · "
        if len(reads) < READS:
            whys = (str(r["not_read"]) if "not_read" in r else _uncached(r) for r in mine)
            why = "; ".join(dict.fromkeys(w for w in whys if w)) or "not reached"
            lines.append(f"{head}not judged: {len(reads)} of {READS} reads ({why})")
            continue
        load = _load_of(reads)
        judged = load is not None and bool(cpus) and load <= LOAD_PER_CPU * cpus
        lines.append(f"{head}{_figures(reads)} · {_said_load(load, cpus)}" + ("" if judged else " · not judged"))
        ms = statistics.median(r["ms"] for r in reads)
        if judged and ms > BUDGET_MS:
            over = f"{ms:.0f} ms of tasks over {BUDGET_MS:.0f} ms after the first paint"
            note.append(f"{name} keeps the browser busy: {over} — {_said_load(load, cpus)}")
    return lines, note


def _reread_said(statuses: list[int]) -> str:
    if not statuses:
        return "no re-read landed"
    return "re-read landed, " + ", ".join(f"{'with' if s == 200 else 'no'} body ({s})" for s in statuses)


def by_hand(
    chromium: Any,
    base: str,
    bound: float,
    reads: int,
    window: float,
    cpus: int | None,
    pages: Sequence[tuple[str, str]] = PAGES,
    root: str | Path | None = None,
) -> int:
    """`--tasks`: `reads` of each of `pages` over `window` seconds, in turn, each printed, then each page's medians
    of the reads that took `app.js` from the cache. 1 where a page has no such read."""
    got: dict[str, list[dict[str, Any]]] = {route: [] for _, route in pages}
    with profiles(root) as folder:
        browsers = _Pages(chromium, folder, SILENT)
        try:
            for n in range(1, reads + 1):
                for name, route in pages:
                    r = browsers.read(base, route, bound, window)
                    head = f"read {n} {name} {route} · "
                    if "ms" not in r:
                        print(f"{head}not read: {r['not_read']}", flush=True)
                        continue
                    why = _uncached(r)
                    cache = f"{why}, not judged" if why else "app.js from the cache"
                    if not why:
                        got[route].append(r)
                    said = f"{_figures([r])} · {_said_load(r['load'], cpus)} · {_reread_said(r['rereads'])}"
                    print(f"{head}{said} · {cache}", flush=True)
        finally:
            browsers.close()
    for name, route in pages:
        if not got[route]:
            print(f"median {name} {route} · no read with app.js from the cache")
            continue
        load = _load_of(got[route])
        judged = len(got[route]) >= READS and load is not None and bool(cpus) and load <= LOAD_PER_CPU * cpus
        said = f"median {name} {route} · {_figures(got[route])} · {_said_load(load, cpus)}"
        print(f"{said} · {len(got[route])} reads" + ("" if judged else " · not judged"), flush=True)
    return 0 if all(got.values()) else 1
