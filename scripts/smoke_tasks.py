"""The smoke's reading of the Queue's long tasks (design §4.5 *Responsiveness* rule 4, *How the figure is read*;
§6 *This repo's smoke*; TD-4496): `figure` makes it from a Chromium trace's events, `smoke_reads` is the smoke's
browser half's reads, `by_hand` is `scripts/smoke.py --tasks`, and `judge` is what the smoke says of them.

A task is judged by its processor time (`tdur`), not the clock's, since on a busy machine a task's length is partly
its wait for a core. Playwright is imported by `smoke.py`'s child alone: nothing here needs it to load."""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from typing import Any

PAGES = (("Queue", "/queue"), ("Queue, needs you", "/queue?filter=needs-you"))
READS = 3  # of each page at a promote, and the fewest a median is judged from
WINDOW = 5.0  # seconds after the first paint a promote reads: no unasked re-read is sent before that
HAND_READS = 9  # `--tasks`'
HAND_WINDOW = 10.0  # rule 4's whole window, a re-read that lands counted
BUSY_WAIT = 10.0  # the longest a read waits, past its window, for the main thread to end the task it is in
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


def read_once(browser: Any, context: Any, url: str, bound: float, window: float) -> dict[str, Any]:
    """One read of one page in its context: a load that is not read (it warms the cache and says whether the rows
    are built), then a load traced to `window` past its first paint and then until the main thread answers: the trace
    holds no event for a task still running as it stops, so the longest would be lost. The figure with the `load` as the read started
    and the re-reads answered in the window, or `{not_read: why}`: a browser's fault is never the build's."""
    try:
        pg = context.new_page()
        try:
            pg.goto(url, wait_until="load", timeout=bound * 1000)
            if pg.evaluate(STILL_LOADING):
                return {"not_read": NOT_LOADED}
        finally:
            pg.close()
        load = load_now()
        pg = context.new_page()
        try:
            browser.start_tracing(page=pg, categories=CATEGORIES)
            try:
                pg.goto(url, wait_until="load", timeout=bound * 1000)
                pg.wait_for_timeout(pg.evaluate(WINDOW_LEFT, window * 1000) + 100)
                pg.wait_for_function("() => true", timeout=BUSY_WAIT * 1000)  # past the task the window ended in
            finally:
                trace = browser.stop_tracing()
            if pg.evaluate(STILL_LOADING):
                return {"not_read": NOT_LOADED}
            rereads = pg.evaluate(REREADS, window * 1000)
        finally:
            pg.close()
        got = figure(json.loads(trace).get("traceEvents") or [], window)
    except Exception as e:
        return _not_read(e)
    return {"not_read": NO_TIMES} if got is None else got | {"load": load, "rereads": rereads}


def _not_read(e: Exception) -> dict[str, str]:
    said = str(e).splitlines()
    return {"not_read": f"{type(e).__name__}: {said[0] if said else ''}"}


def worst(bound: float, window: float = WINDOW) -> float:
    """The longest one read may take: its two loads at their bound, its window and the wait past it."""
    return 2 * bound + window + BUSY_WAIT


def reads_bound(bound: float) -> float:
    """The longest the smoke's reads may take, which the browser half's uncut timeout grows by."""
    return len(PAGES) * READS * worst(bound)


def smoke_reads(browser: Any, base: str, bound: float, end: float, init: str) -> None:
    """The smoke's reads, a JSON line each as it is made: `READS` of each page, the two in turn, one context a page
    (`init` run in it before the page's own scripts). No read starts that could end past `end` (`time.monotonic`)."""
    print(json.dumps({"reading_tasks": True}), flush=True)
    contexts: dict[str, Any] = {}
    for _ in range(READS):
        for name, route in PAGES:
            if time.monotonic() + worst(bound) > end:
                got: dict[str, Any] = {"not_read": NO_TIME}
            else:
                try:
                    if route not in contexts:
                        contexts[route] = _context(browser, init)
                except Exception as e:  # a browser lost in the other page's read
                    got = _not_read(e)
                else:
                    got = read_once(browser, contexts[route], base + route, bound, WINDOW)
            print(json.dumps({"tasks": name, "route": route} | got), flush=True)


def _context(browser: Any, init: str) -> Any:
    context = browser.new_context(service_workers="block")
    context.add_init_script(init)
    return context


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


def judge(rows: list[dict[str, Any]], cpus: int | None) -> tuple[list[str], list[str]]:
    """What the smoke says of the browser half's read rows: `(a log line a page, the note's lines)`. A page is judged
    from `READS` figures at a median load of up to `LOAD_PER_CPU` a CPU; over `BUDGET_MS` there is a line for the
    note, which fails nothing."""
    lines, note = [], []
    for name, route in PAGES:
        mine = [r for r in rows if r.get("tasks") and r.get("route") == route]
        reads = [r for r in mine if "ms" in r]
        head = f"tasks {name} {route} · "
        if len(reads) < READS:
            why = "; ".join(dict.fromkeys(str(r["not_read"]) for r in mine if "not_read" in r)) or "not reached"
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


def by_hand(browser: Any, base: str, bound: float, reads: int, window: float, cpus: int | None) -> int:
    """`--tasks`: `reads` of each page over `window` seconds, the two in turn, each printed, then each page's medians.
    1 where a page has no read at all."""
    contexts = {route: _context(browser, SILENT) for _, route in PAGES}
    got: dict[str, list[dict[str, Any]]] = {route: [] for _, route in PAGES}
    for n in range(1, reads + 1):
        for name, route in PAGES:
            r = read_once(browser, contexts[route], base + route, bound, window)
            head = f"read {n} {name} {route} · "
            if "ms" not in r:
                print(f"{head}not read: {r['not_read']}", flush=True)
                continue
            got[route].append(r)
            print(f"{head}{_figures([r])} · {_said_load(r['load'], cpus)} · {_reread_said(r['rereads'])}", flush=True)
    for name, route in PAGES:
        if not got[route]:
            print(f"median {name} {route} · no read")
            continue
        load = _load_of(got[route])
        judged = len(got[route]) >= READS and load is not None and bool(cpus) and load <= LOAD_PER_CPU * cpus
        said = f"median {name} {route} · {_figures(got[route])} · {_said_load(load, cpus)}"
        print(f"{said} · {len(got[route])} reads" + ("" if judged else " · not judged"), flush=True)
    return 0 if all(got.values()) else 1
