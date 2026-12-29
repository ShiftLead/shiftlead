"""`scripts/smoke_tasks.py`, the smoke's reading of the Queue's long tasks (design §4.5 *Responsiveness* rule 4, *How
the figure is read*; §6 *This repo's smoke*; TD-4496): the figure from made traces, the smoke's reads and what it says
of them against fakes, and the two in a real browser against small pages."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, Response
from test_smoke import SCRIPT, _run, _venv, sm, stub  # noqa: F401 - `stub` is a fixture

tasks = sm.smoke_tasks

PAINT = 1_000_000  # a made trace's first paint, µs
MAIN, OTHER = (10, 11), (10, 12)


def _paint(ts: int = PAINT, thread: tuple[int, int] = MAIN) -> dict:
    return {"name": "firstPaint", "ph": "R", "ts": ts, "pid": thread[0], "tid": thread[1]}


def _task(at_ms: float, wall: float, cpu: float | None, thread: tuple[int, int] = MAIN) -> dict:
    """A task `at_ms` after the first paint, `wall` long by the clock and `cpu` of processor time (ms)."""
    e = {"name": "RunTask", "ph": "X", "ts": PAINT + int(at_ms * 1000), "dur": int(wall * 1000)}
    e |= {"pid": thread[0], "tid": thread[1]}
    return e if cpu is None else e | {"tdur": int(cpu * 1000)}


def test_a_task_is_counted_by_its_processor_time_not_the_clocks():
    got = tasks.figure([_paint(), _task(10, 80, 20), _task(200, 60, 55)])
    assert got == {"ms": 55.0, "largest": 55.0, "clock": 140.0}
    assert tasks.figure([_paint(), _task(10, 80, 20)]) == {"ms": 0.0, "largest": 0.0, "clock": 80.0}
    assert tasks.figure([_paint(), _task(10, 90, 50)])["ms"] == 0.0  # over 50 ms, not at it


def test_the_straddling_task_is_whole_and_what_is_before_past_or_elsewhere_is_not_counted():
    events = [
        _paint(),
        _task(-40, 100, 90),  # straddles the paint: counted whole
        _task(-500, 200, 180),  # ends before it
        _task(4990, 100, 70),  # starts inside the window and ends past it: whole
        _task(5000, 100, 99),  # past the window
        _task(100, 100, 99, OTHER),
        _paint(PAINT + 3_000_000, OTHER),  # a later paint is not the page's first
    ]
    assert tasks.figure(events) == {"ms": 160.0, "largest": 90.0, "clock": 200.0}
    assert tasks.figure(events, window=10.0)["ms"] == 259.0


@pytest.mark.parametrize(
    "events",
    [
        [_paint(), _task(10, 80, None)],
        [_paint(), _task(10, 80, 70), _task(100, 5, None)],  # one of them is enough: a part would read low
        [_task(10, 80, 70)],  # no first paint
        [_paint()],  # no task
        [],
    ],
)
def test_a_trace_without_processor_times_gives_no_figure(events):
    assert tasks.figure(events) is None


def _rows(ms: float, load: float, route: str = "/queue", n: int = 3, **kw) -> list[dict]:
    name = dict((r, p) for p, r in tasks.PAGES)[route]
    row = {"tasks": name, "route": route, "ms": ms, "clock": 427.0, "largest": 98.0, "load": load, "rereads": []}
    return [row | kw for _ in range(n)]


def _half(rows: list[dict]) -> list[dict]:
    pages = [{"page": p, "route": r, "error": None} for p, r in sm.PAGES]
    return [*pages, {"reading_tasks": True}, *rows]


NEEDS = "/queue?filter=needs-you"


def _smoke(tmp_path, port, capsys, rows: list[dict]):
    return _run(tmp_path, port, capsys, venv=_venv(tmp_path, _half(rows)), cpus=24)


def test_over_the_bound_at_a_judged_load_is_a_line_on_the_note_and_fails_nothing(tmp_path, stub, capsys):  # noqa: F811
    code, lines = _smoke(tmp_path, stub[0], capsys, _rows(340, 30.1) + _rows(176, 30.1, NEEDS))
    assert code == 0, lines[-1]
    said = "tasks Queue /queue · 340 ms of processor time (427 by the clock), largest 98 · load 30.1 on 24 CPUs"
    assert said in lines
    note = "Queue keeps the browser busy: 340 ms of tasks over 300 ms after the first paint — load 30.1 on 24 CPUs"
    assert lines[-1] == f"smoke passed; {note}"


def test_past_the_load_it_is_not_judged_and_the_note_has_no_line(tmp_path, stub, capsys):  # noqa: F811
    code, lines = _smoke(tmp_path, stub[0], capsys, _rows(900, 36.1) + _rows(900, 36.0, NEEDS))
    assert code == 0 and "load 36.1 on 24 CPUs · not judged" in "\n".join(lines)
    note = "Queue, needs you keeps the browser busy: 900 ms of tasks over 300 ms after the first paint"
    assert lines[-1] == f"smoke passed; {note} — load 36.0 on 24 CPUs"  # one and a half a CPU is still judged


def test_the_figure_is_the_median_and_needs_all_three_reads():
    rows = _rows(100, 10, n=1) + _rows(900, 10, n=1) + _rows(310, 50, n=1)
    lines, note = tasks.judge(rows, 24)
    assert "310 ms of processor time" in lines[0] and "load 10.0" in lines[0] and note[0].startswith("Queue keeps")
    lines, note = tasks.judge(_rows(900, 10, n=2), 24)
    assert lines[0] == "tasks Queue /queue · not judged: 2 of 3 reads (not reached)" and not note


def test_a_page_not_read_is_said_in_the_log_with_why(tmp_path, stub, capsys):  # noqa: F811
    rows = [{"tasks": "Queue", "route": "/queue", "not_read": tasks.NOT_LOADED}] * 3
    rows += [{"tasks": "Queue, needs you", "route": NEEDS, "not_read": tasks.NO_TIME}] * 3
    code, lines = _smoke(tmp_path, stub[0], capsys, rows)
    assert code == 0 and lines[-1] == "smoke passed"
    assert "tasks Queue /queue · not judged: 0 of 3 reads (the rows are still loading)" in lines
    assert f"tasks Queue, needs you {NEEDS} · not judged: 0 of 3 reads (no time left before the deadline)" in lines


class _Traced:
    """A fake browser for the reads: `loading` pages say their rows are loading, `trace` is what tracing gives."""

    def __init__(self, loading: tuple[str, ...] = (), trace: bytes | Exception = b""):
        self.loading, self.trace, self.contexts, self.gotos = loading, trace, [], []

    def new_context(self, service_workers):
        self.contexts.append(context := _Context(self))
        return context

    def start_tracing(self, page, categories):
        if isinstance(self.trace, Exception):
            raise self.trace

    def stop_tracing(self):
        return self.trace


class _Context:
    def __init__(self, browser: _Traced):
        self.browser, self.scripts = browser, []

    def add_init_script(self, script):
        self.scripts.append(script)

    def new_page(self):
        browser = self.browser

        class Page:
            def goto(self, url, wait_until, timeout):
                self.url = url
                browser.gotos.append(url)

            def evaluate(self, script, arg=None):
                if script == tasks.STILL_LOADING:
                    return any(self.url.endswith(r) for r in browser.loading)
                return [] if script == tasks.REREADS else 0

            def wait_for_timeout(self, ms):
                pass

            def wait_for_function(self, script, timeout):
                pass

            def close(self):
                pass

        return Page()


def _reads(browser, capsys, end: float | None = None, bound: float = 20.0) -> list[dict]:
    tasks.smoke_reads(browser, "http://ui", bound, time.monotonic() + 3600 if end is None else end, "init")
    return [r for r in map(json.loads, capsys.readouterr().out.splitlines()) if "tasks" in r]


def test_the_reads_are_three_of_each_in_turn_one_context_a_page_each_after_an_unread_load(capsys):
    trace = json.dumps({"traceEvents": [_paint(), _task(10, 80, 70)]}).encode()
    browser = _Traced(trace=trace)
    rows = _reads(browser, capsys)
    assert [r["route"] for r in rows] == ["/queue", NEEDS] * 3 and all(r["ms"] == 70.0 for r in rows)
    assert [c.scripts for c in browser.contexts] == [["init"], ["init"]]
    assert browser.gotos == [f"http://ui{r}" for r in ["/queue", "/queue", NEEDS, NEEDS] * 3]


@pytest.mark.parametrize(
    "browser,why",
    [
        (_Traced(loading=("/queue", "needs-you")), tasks.NOT_LOADED),
        (_Traced(trace=RuntimeError("Tracing is not supported\n at x")), "RuntimeError: Tracing is not supported"),
        (_Traced(trace=json.dumps({"traceEvents": [_paint(), _task(1, 80, None)]}).encode()), tasks.NO_TIMES),
    ],
)
def test_a_read_that_cannot_be_made_says_why_and_raises_nothing(capsys, browser, why):
    assert [r.get("not_read") for r in _reads(browser, capsys)] == [why] * 6


def test_a_browser_lost_in_the_first_pages_read_leaves_the_other_pages_reads_said_not_raised(capsys):
    class Dies(_Traced):
        def new_context(self, service_workers):
            if self.contexts:
                raise RuntimeError("Target closed")
            return super().new_context(service_workers)

    trace = json.dumps({"traceEvents": [_paint(), _task(10, 80, 70)]}).encode()
    rows = _reads(Dies(trace=trace), capsys)
    assert [r.get("not_read") for r in rows] == [None, "RuntimeError: Target closed"] * 3


@pytest.mark.parametrize("reading", [True, False])
def test_the_childs_exit_fails_nothing_once_the_task_reads_have_begun(tmp_path, monkeypatch, reading):
    rows = _half([])
    out = "".join(json.dumps(r) + "\n" for r in (rows if reading else rows[:-1]))
    exited = subprocess.CompletedProcess([], 1, out, "boom\n")
    monkeypatch.setattr(sm.subprocess, "run", lambda *a, **kw: exited)
    lines, why, _, _, cut = sm.browser(tmp_path / "python", "http://ui")
    said = "the browser half exited 1: boom"
    assert not cut and why == (None if reading else said)
    assert (f"tasks: {said}" in lines) == reading


def test_no_read_starts_that_could_end_past_the_time_left(capsys):
    browser = _Traced()
    rows = _reads(browser, capsys, end=time.monotonic() + tasks.worst(20.0) - 1)
    assert [r["not_read"] for r in rows] == [tasks.NO_TIME] * 6 and not browser.gotos


def test_the_uncut_timeout_grows_by_the_reads_and_the_child_is_told_what_is_left(tmp_path, monkeypatch):
    got = []

    def run(argv, *a, **kw):
        got.append((argv, kw["timeout"]))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(sm.subprocess, "run", run)
    assert tasks.reads_bound(sm.PAGE_BOUND) == 330.0
    sm.browser(tmp_path / "python", "http://ui", timeout=123.0)
    argv, timeout = got[0]
    assert timeout == 123.0 and argv[argv.index("--tasks-left") + 1] == "123"


def test_a_cut_in_the_reads_fails_nothing(tmp_path, monkeypatch):
    """The pages are all done once the reads begin, so even the uncut timeout there is no failure of the build."""
    out = "".join(json.dumps(r) + "\n" for r in _half(_rows(100, 1, n=1)))

    def run(argv, *a, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"], output=out.encode())

    monkeypatch.setattr(sm.subprocess, "run", run)
    lines, why, _, rows, cut = sm.browser(tmp_path / "python", "http://ui")
    assert why is None and cut and {r["route"] for r in rows if "page" in r} == {r for _, r in sm.PAGES}
    assert not any("tasks" in ln for ln in lines)


def test_the_reading_before_the_install_reads_no_tasks(tmp_path, monkeypatch, capsys):
    got = []

    def run(argv, *a, **kw):
        got.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    python = tmp_path / "python"
    python.touch()
    monkeypatch.setattr(sm.subprocess, "run", run)
    sm.before_browser(python, "http://ui")
    assert "--once" in got[0] and "--tasks-left" not in got[0]


def test_tasks_by_hand_runs_under_the_smoke_venv_against_the_installed_ui_or_the_address_given(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(sm.subprocess, "run", lambda argv: got.append(argv) or subprocess.CompletedProcess(argv, 0))
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").touch()
    assert sm.tasks("", 9, 10.0, unit=tmp_path / "none", venv=venv) == 0
    assert got[0][2:] == ["--browser", "http://127.0.0.1:8765", "--tasks", "--reads", "9", "--window", "10"]
    assert sm.tasks("http://scratch:1", 3, 5.0, venv=venv) == 0 and got[1][3] == "http://scratch:1"
    assert sm.tasks("", 9, 10.0, venv=tmp_path / "no-venv") == 1 and len(got) == 2


# A page that works its main thread after its first paint (a fixed amount of work, so its processor time does not
# depend on the machine's load), and says it is looked at every way `app.js` could tell the home, plus every way it
# could send something but a GET. Its quiet view does the same and no work.
PAGE = """<!doctype html><html><body><p>Queue</p><iframe name=sink hidden></iframe>
<form method=post action=/sent target=sink><input name=x></form><script>
const ws = new WebSocket(`ws://${location.host}/events`);
ws.onopen = () => { ws.send(JSON.stringify({ visible: document.visibilityState === "visible" }));
  ws.send(JSON.stringify({ seen: document.visibilityState })); };
fetch("/api/person/inbox?counts=1&watching=1");
setTimeout(() => fetch("/queue?part=1&watching=1"), 200);  // a re-read, after the paint
fetch("/sent", { method: "POST", body: "x" });
fetch(new Request("/sent", { method: "DELETE" }));
const x = new XMLHttpRequest(); x.open("POST", "/sent"); x.send("x");
navigator.sendBeacon("/sent", "x");
const spin = () => { const t0 = performance.now(); while (performance.now() - t0 < 2000); };
if (LATE) new PerformanceObserver((_, o) => { o.disconnect(); setTimeout(spin, 2000); })
  .observe({ type: "paint", buffered: true });
setTimeout(() => { document.forms[0].submit(); document.forms[0].requestSubmit(); }, 50);
if (BUSY) setTimeout(() => { let n = 0; for (let i = 0; i < 4e8; i++) n += i % 7; document.title = n; }, 300);
</script></body></html>
"""


@pytest.fixture
def queue_pages():
    """A server of `PAGE` as the Queue (busy) and its needs-you view (quiet): its address, what each stream said and
    every request as `(method, path, query)`."""
    app = FastAPI()
    said: list[dict] = []
    asked: list[tuple[str, str, str]] = []

    @app.middleware("http")
    async def log(request: Request, call_next):
        asked.append((request.method, request.url.path, request.url.query))
        return await call_next(request)

    @app.websocket("/events")
    async def events(ws: WebSocket):
        await ws.accept()
        async for text in ws.iter_text():
            said.append(json.loads(text))

    @app.get("/late/queue")  # quiet but for one long task that starts inside a 3 s window and ends past it
    async def late():
        return HTMLResponse(PAGE.replace("BUSY", "false").replace("LATE", "true"))

    @app.get("/queue")
    async def queue(request: Request):
        if "part" in request.query_params:
            return Response("{}", media_type="application/json")
        busy = "false" if "filter" in request.query_params else "true"
        return HTMLResponse(PAGE.replace("BUSY", busy).replace("LATE", "false"))

    @app.get("/{route:path}")
    async def other(route: str):
        return HTMLResponse("<!doctype html><html><body>ok</body></html>")

    sock = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{sock.getsockname()[1]}", said, asked
    server.should_exit = True
    t.join(10)
    sock.close()


@pytest.mark.integration
def test_tasks_reads_a_busy_page_apart_from_a_quiet_one_and_tells_the_home_nothing(queue_pages, browser_python):
    url, said, asked = queue_pages
    argv = [browser_python, str(SCRIPT), "--browser", url, "--tasks", "--reads", "1", "--window", "3"]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    ms = {ln.split(" · ")[0]: int(ln.split(" · ")[1].split()[0]) for ln in p.stdout.splitlines() if "median" in ln}
    assert ms["median Queue /queue"] > 100 > ms["median Queue, needs you /queue?filter=needs-you"], p.stdout
    assert "re-read landed, with body (200)" in p.stdout
    assert {method for method, _, _ in asked} == {"GET"}
    assert not any("watching" in query for _, _, query in asked)
    assert [m for m in said if "visible" in m] and not any(m.get("visible") for m in said)
    assert {m["seen"] for m in said if "seen" in m} == {"visible"}  # the document stays seen: a re-read draws


@pytest.mark.integration
def test_a_long_task_still_running_as_the_window_ends_is_counted(queue_pages, browser_python):
    url, _, _ = queue_pages
    argv = [browser_python, str(SCRIPT), "--browser", f"{url}/late", "--tasks", "--reads", "1", "--window", "3"]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    clock = [int(ln.split("(")[1].split()[0]) for ln in p.stdout.splitlines() if ln.startswith("median")]
    assert len(clock) == 2 and min(clock) > 1500, p.stdout


@pytest.mark.integration
def test_the_smokes_reads_tell_a_busy_page_from_a_quiet_one(queue_pages, browser_python):
    url, said, _ = queue_pages
    argv = [browser_python, str(SCRIPT), "--browser", url, "--tasks-left", "400"]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    rows = [r for r in map(json.loads, p.stdout.splitlines()) if "tasks" in r]
    busy, quiet = ([r["ms"] for r in rows if r["route"] == route] for _, route in tasks.PAGES)
    assert len(busy) == len(quiet) == 3 and min(busy) > 100 > max(quiet), p.stdout
    assert {m["seen"] for m in said if "seen" in m} == {"hidden"}  # the smoke's pages say no one is looking
