"""`scripts/smoke.py`, this repo's smoke (design §6 *The smoke*, *This repo's smoke*; TD-812): against a stub
server and a stub `ao`, never the live UI."""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import importlib.util
import io
import json
import re
import socket
import subprocess
import sys
import threading
import time
import types
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, Response

from shiftlead import service

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "smoke.py"
PAGE = b"<!doctype html><html><body>ok</body></html>\n"
BIG = b"<!doctype html><html><body>" + b"<p>row</p>" * 20_000 + b"</body></html>\n"  # ~195 KB, ~1 KB gzipped
HUGE = {kb: b"<!doctype html><html><body>" + b"x" * (kb * 1024) + b"</body></html>\n" for kb in (840, 900, 1100)}
TIMING = "rpc_list;dur=12, inbox;dur=210.4, render;dur=250.5, total;dur=480"


def _load():
    spec = importlib.util.spec_from_file_location("smoke", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sm = _load()


@pytest.fixture(autouse=True)
def first_byte(monkeypatch):
    """Every load's first byte reads 0.01 s, or the next of `first_byte[route]`: what the budget judges is then
    the test's figure and never this machine's load (TD-2109). A load that got no answer keeps its None."""
    planned: dict[str, list[float]] = {}
    real = sm.fetch

    def fetch(*a, **kw):
        got = real(*a, **kw)
        if got["first"] is None:
            return got
        return got | {"first": planned[got["route"]].pop(0) if planned.get(got["route"]) else 0.01}

    monkeypatch.setattr(sm, "fetch", fetch)
    return planned


@pytest.fixture
def clock(monkeypatch):
    """The smoke's own clock, moved by the test alone: `now` is its reading, and a sleep moves it on and is put on
    `slept`. What fits a deadline is then the test's figure and never this machine's speed (TD-3307)."""
    c = types.SimpleNamespace(now=0.0, slept=[])

    def sleep(secs):
        c.slept.append(secs)
        c.now += secs

    monkeypatch.setattr(sm, "time", types.SimpleNamespace(monotonic=lambda: c.now, sleep=sleep))
    return c


@pytest.fixture
def stub():
    """A UI that answers every page with `TIMING` as its `Server-Timing`, and `behave[route]` to break one: an
    int is its status, a list one of these a request in turn, `cut` a body with no `</html>`, `short` a body cut
    short of its Content-Length, a float
    seconds of delay, `big` a page past the budget's
    150 KB sent plain, `gzip` the same page gzipped to a request that takes it, `badgzip` that gzip with its
    deflate stream broken,
    `bytes` a body of its own, gzipped to a request that takes it. `seen` is every route asked."""
    behave: dict[str, object] = {}
    seen: list[str] = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            b = behave.get(self.path)
            if isinstance(b, list):  # a plan, one item a request; spent, the page answers
                b = b.pop(0) if b else None
            if isinstance(b, float):
                time.sleep(b)
            body = PAGE[:20] if b == "cut" else BIG if b in ("big", "gzip") else PAGE
            body = b if isinstance(b, bytes) else body
            takes = "gzip" in (self.headers.get("Accept-Encoding") or "")
            zipped = (isinstance(b, bytes) or b in ("gzip", "badgzip")) and takes
            body = gzip.compress(body) if zipped else body
            body = body[:10] + b"\xff" * 8 + body[18:] if b == "badgzip" else body  # a deflate stream that breaks
            self.send_response(b if isinstance(b, int) else 200)
            self.send_header("Server-Timing", TIMING)
            if zipped:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body) + (100 if b == "short" else 0)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.handle_error = lambda *a: None  # a load the smoke cut at its bound leaves its writer a broken pipe
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield srv.server_address[1], behave, seen
    srv.shutdown()
    srv.server_close()


def _unit(tmp_path: Path, port: int, bind: str = "127.0.0.1") -> Path:
    u = tmp_path / "shiftlead-ui.service"
    u.write_text(service.unit_text("shiftlead-ui", bind=bind, port=port))
    return u


AO = """#!{python}
import json, os, pathlib, sys, time
time.sleep(float(os.environ.get("SMOKE_AO_DELAY") or 0))  # a loaded host's slow start, on demand (TD-2985)
d = pathlib.Path({tmp!r})
with open(d / "ao.log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
plan_file = d / "ao-plan.json"
plan = json.loads(plan_file.read_text()) if plan_file.exists() else {{}}
q = plan.get(sys.argv[1]) or []
m = q.pop(0) if q else "ok"
plan_file.write_text(json.dumps(plan))
if m == "hang":
    time.sleep(5)
if m == "fail":
    sys.exit(print("boom: " + sys.argv[1], file=sys.stderr) or 2)
if m == "down":
    sys.exit(print("the host agent is not answering", file=sys.stderr) or 3)
if m == "prose":
    sys.exit(print("not json") or 0)
if m in ("null", "nocommit"):
    sys.exit(print(json.dumps({{"build": None if m == "null" else {{}}}})) or 0)
if m.startswith("build:"):
    sys.exit(print(json.dumps({{"build": {{"built_from": {{"commit": m[6:]}}}}}})) or 0)
print('{{"ok": true}}')
"""


# The bound for a stub `ao` call a test means to answer: far above an interpreter's start on a loaded host (0.04 to
# 0.17 s at a load of 22) and a third of a second more (`SMOKE_AO_DELAY=0.3` passes the suite), and far below a
# `hang` (TD-2985).
ANSWER = 1.5


def _ao(tmp_path: Path, fail: str | None = None, prose: str | None = None, plan: dict | None = None) -> str:
    """A stub `ao` that answers JSON, or follows `plan`: each subcommand's list, one item a call — `hang` (5 s),
    `fail` (exit 2), `down` (exit 3), `prose` (exit 0, not JSON), `build:<sha>`, `null` (a null `build`), `nocommit`,
    `ok` — then answers. `fail` and
    `prose` name a subcommand that does so on every call. It logs every argv."""
    plan = dict(plan or {})
    for name, how in ((fail, "fail"), (prose, "prose")):
        if name:
            plan[name] = [how] * 9
    (tmp_path / "ao-plan.json").write_text(json.dumps(plan))
    a = tmp_path / "ao"
    a.write_text(AO.format(python=sys.executable, tmp=str(tmp_path)))
    a.chmod(0o755)
    return str(a)


ACTIVE = {"LoadState": "loaded", "ActiveState": "active", "Result": "success"}
AGENT_MEM = {"MemoryCurrent": str(int(7.9 * 2**30)), "MemoryMax": str(8 * 2**30)}
LOAD = "host: load 14.2 on 4 CPUs, swap 3.0 GB used, agent 7.9 of 8 GB"


def _systemctl(tmp_path: Path, agent: dict | None = None, ui: dict | None = None, how: str = "ok") -> str:
    """A fake `systemctl` answering `show` with each unit's properties (active, by default), or failing as with no
    user bus (`how="nobus"`), or hanging (`how="hang"`); it logs every call."""
    d = tmp_path / "sysd"
    d.mkdir(exist_ok=True)
    blocks = [
        "\n".join(f"{k}={v}" for k, v in ({**ACTIVE, **AGENT_MEM, **(agent or {})}).items()),
        "\n".join(
            f"{k}={v}" for k, v in ({**ACTIVE, "MemoryCurrent": "1", "MemoryMax": "infinity", **(ui or {})}).items()
        ),
    ]
    (d / "out").write_text("\n\n".join(blocks) + "\n")
    (d / "log").unlink(missing_ok=True)
    f = d / "systemctl"
    body = {"ok": f"cat {d}/out", "nobus": 'echo "Failed to connect to bus: No medium found" >&2; exit 1',
            "hang": "exec sleep 5"}[how]  # fmt: skip
    f.write_text(f'#!/bin/sh\necho "$*" >> {d}/log\n{body}\n')
    f.chmod(0o755)
    return str(f)


def _proc(tmp_path: Path) -> Path:
    d = tmp_path / "proc"
    d.mkdir(exist_ok=True)
    (d / "loadavg").write_text("14.20 9.10 5.00 3/900 12345\n")
    (d / "meminfo").write_text("MemTotal: 16000000 kB\nSwapTotal: 4194304 kB\nSwapFree: 1048576 kB\n")
    return d


def _run(tmp_path, port, capsys, **kw):
    kw.setdefault("unit", _unit(tmp_path, port))
    kw.setdefault("venv", tmp_path / "no-venv")
    if "ao" not in kw:
        kw["ao"] = _ao(tmp_path)
    if "systemctl" not in kw:
        kw["systemctl"] = _systemctl(tmp_path)
    if "proc" not in kw:
        kw["proc"] = _proc(tmp_path)
    kw.setdefault("cpus", 4)
    kw.setdefault("pause", 0.05)
    kw.setdefault("settle", 0.0)  # a home long started: the three minutes have their own tests (TD-4315)
    kw.setdefault("before_file", tmp_path / sm.BEFORE_FILE)
    kw.setdefault("press_path", tmp_path / "no-presses.jsonl")
    code = sm.smoke(wait_bound=kw.pop("wait_bound", 3.0), **kw)
    lines = capsys.readouterr().out.strip().splitlines()
    return code, lines


def test_the_page_list_has_no_focus_and_the_reads_no_inbox():
    routes = [r for _, r in sm.PAGES]
    assert routes == ["/", "/inbox", "/queue", "/repo/shiftlead", "/settings"]
    assert not any(r.startswith("/focus") for r in routes)
    assert all(a[0] != "inbox" for a in sm.AO_READS)
    assert sm.PAGE_BOUND == 20.0 and sm.WAIT_BOUND == 90.0


def test_the_address_is_the_units_bind_and_port_and_the_defaults_without_one(tmp_path):
    assert sm.address(_unit(tmp_path, 8799, "100.64.0.5")) == ("100.64.0.5", 8799)
    assert sm.address(_unit(tmp_path, 8799, "0.0.0.0")) == ("127.0.0.1", 8799)
    u = tmp_path / "shiftlead-ui.service"
    u.write_text("[Service]\nExecStart=/v/bin/shiftlead-ui\n")
    assert sm.address(u) == ("127.0.0.1", service.DEFAULT_PORT)
    assert sm.address(tmp_path / "absent.service") == ("127.0.0.1", service.DEFAULT_PORT)
    assert sm.address(_unit(tmp_path, 8799, "::1")) == ("::1", 8799)  # the base brackets it
    assert sm.DEFAULT_PORT == service.DEFAULT_PORT and sm.UNIT == service.UNIT_DIR / "shiftlead-ui.service"


def test_a_healthy_ui_passes_with_a_line_per_load_and_the_browser_half_skipped(tmp_path, stub, capsys):
    port, _, seen = stub
    code, lines = _run(tmp_path, port, capsys)
    assert code == 0 and lines[-1] == f"smoke passed; {sm.SKIPPED}"
    assert sorted(seen) == sorted(r for _, r in sm.PAGES for _ in range(2))  # each page twice: cold, then judged
    inbox = [ln for ln in lines if ln.startswith("Inbox /inbox · ")]
    steps = "rpc_list 12 ms, inbox 210 ms, render 250 ms, total 480 ms"  # the page's `Server-Timing`, in its order
    assert inbox[0].startswith("Inbox /inbox · cold · 200 · first byte ")
    assert inbox[1].startswith("Inbox /inbox · 200 · first byte ")
    assert all(ln.endswith(f"· {len(PAGE)} bytes · {steps}") for ln in inbox) and len(inbox) == 2
    assert (tmp_path / "ao.log").read_text().splitlines() == [
        "status --json",
        "repo --json",
        "promote status --json",
        "service status --json",
    ]
    assert "build check skipped: no SHIFTLEAD_PROMOTE_SHA (a smoke run by hand)" in lines


@pytest.mark.parametrize(
    ("behave", "why"),
    [
        (500, "smoke failed: Queue /queue: status 500"),
        ("cut", "smoke failed: Queue /queue: the body does not end its </html> (20 bytes)"),
        (0.8, "smoke failed: Queue /queue: no answer within 0.5 s"),
        ("short", "smoke failed: Queue /queue: IncompleteRead"),
        ("badgzip", "smoke failed: Queue /queue: its gzipped body does not read: "),
    ],
)
def test_each_page_failure_is_the_last_line(tmp_path, stub, capsys, behave, why):
    port, b, _ = stub
    b["/queue"] = behave
    code, lines = _run(tmp_path, port, capsys, bound=0.5)
    assert code == 1 and lines[-1].startswith(why)


def test_a_page_over_its_budget_is_told_with_its_longest_step_and_fails_nothing(tmp_path, stub, first_byte, capsys):
    """§4.5 *Page loads*' budget, told on the last line — the promote's note (§6 *This repo's smoke*, TD-881):
    first byte by page, the HTML on the wire, and the judged load alone."""
    port, b, _ = stub
    b.update({"/inbox": "big", "/queue": "gzip"})
    first_byte["/settings"] = [0.25, 0.25]
    code, lines = _run(tmp_path, port, capsys)
    assert code == 0 and lines[-1].startswith("smoke passed; Inbox over budget: 195 KB of HTML over 150 KB")
    told = lines[-1].split("; ")
    assert told[1] == "Inbox over budget: 195 KB of HTML over 150 KB — longest step render 250 ms"
    assert told[2] == "Settings over budget: first byte 0.25 s over 0.2 s — longest step render 250 ms"
    assert told[3:] == [sm.SKIPPED]  # the Queue, gzipped on the wire, is under; so is every other page
    queue = [ln for ln in lines if ln.startswith("Queue /queue · ")]
    assert all(f"· {len(gzip.compress(BIG))} bytes ·" in ln for ln in queue)  # what the wire carried
    b.clear()
    code, lines = _run(tmp_path, port, capsys)
    assert code == 0 and lines[-1] == f"smoke passed; {sm.SKIPPED}"  # every page under: nothing told


def test_a_page_over_its_decoded_budget_is_told_though_it_holds_on_the_wire(tmp_path, stub, first_byte, capsys):
    """§6 *This repo's smoke* (TD-4345): a page's size decoded, past 850 KB on the Queue and 1 MB elsewhere, is told
    in the design's words and fails nothing. 900 KB is over on the Queue alone, 840 KB under on it."""
    port, b, _ = stub
    b.update({"/queue": HUGE[900], "/inbox": HUGE[1100], "/": HUGE[900]})
    code, lines = _run(tmp_path, port, capsys)
    step = " — longest step render 250 ms"
    assert code == 0 and lines[-1].split("; ") == [
        "smoke passed",
        "Inbox over budget: 1100 KB of HTML decoded over 1 MB" + step,
        "Queue over budget: 900 KB of HTML decoded over 850 KB" + step,
        sm.SKIPPED,
    ]
    b.clear()
    b["/queue"] = HUGE[840]
    code, lines = _run(tmp_path, port, capsys)
    assert code == 0 and lines[-1] == f"smoke passed; {sm.SKIPPED}"


def test_a_page_over_both_sizes_says_both_on_its_one_line():
    got = {"page": "Queue", "route": "/queue", "first": 0.1, "bytes": 200 * 1024, "decoded": 990 * 1024, "timing": ""}
    assert sm.over_budget(got) == ("Queue over budget: 200 KB of HTML over 150 KB, 990 KB of HTML decoded over 850 KB")


def test_a_page_over_budget_whose_longest_step_is_its_loops_lag_names_it():
    """`lag` is read as any step (§6 *The smoke*; §4.5 *The Inbox's own time*, TD-3261): beside the steps, never the
    total, and named when it is the longest."""
    got = {"page": "Inbox", "route": "/inbox", "first": 1.4, "bytes": 1000, "decoded": 1000}
    got["timing"] = "rpc_list;dur=40.0, sections;dur=120.0, render;dur=80.0, lag;dur=610.0, total;dur=1400.0"
    assert sm.over_budget(got).endswith("— longest step lag 610 ms")
    got["timing"] = "sections;dur=700.0, lag;dur=30.0, total;dur=1400.0"
    assert sm.over_budget(got).endswith("— longest step sections 700 ms")


def test_the_budget_judges_the_second_load_not_the_cold_one(tmp_path, stub, first_byte, capsys):
    """Each page is loaded twice and the second judged (§6 *This repo's smoke*, TD-886): a slow cold load tells
    nothing."""
    port, _, _ = stub
    first_byte["/settings"] = [0.25, 0.01]
    code, lines = _run(tmp_path, port, capsys)
    settings = [ln for ln in lines if ln.startswith("Settings /settings · ")]
    assert settings[0].startswith("Settings /settings · cold · 200 · first byte 0.25 s")  # over its budget
    assert code == 0 and lines[-1] == f"smoke passed; {sm.SKIPPED}"


def test_a_failing_page_keeps_its_steps_on_its_line(tmp_path, stub, capsys):
    """A page answering 500 still says where its time went: its `Server-Timing` is read off the error (TD-886)."""
    port, b, _ = stub
    b["/queue"] = 500
    code, lines = _run(tmp_path, port, capsys)
    queue = [ln for ln in lines if ln.startswith("Queue /queue · ")]
    assert code == 1 and queue and queue[0].endswith("rpc_list 12 ms, inbox 210 ms, render 250 ms, total 480 ms")


def test_the_budget_is_the_designs():
    assert sm.BUDGET == {"/": 0.5, "/inbox": 0.5, "/queue": 0.5, "/repo/shiftlead": 0.5, "/settings": 0.2}
    assert set(sm.BUDGET) == {r for _, r in sm.PAGES}
    assert sm.WIRE_BUDGET == 150 * 1024 and sm.DOM_BUDGET == 1.0
    assert sm.DECODED_BUDGET == {"/queue": (850 * 1024, "850 KB")} and sm.DECODED_DEFAULT == (1024 * 1024, "1 MB")
    assert sm.steps_of("a;dur=1.5, b;desc=x, c;desc=y;dur=3") == [("a", 1.5), ("c", 3.0)]


def test_a_ui_that_never_answers_fails_and_an_ao_read_that_fails_names_it(tmp_path, stub, capsys):
    port, _, _ = stub
    code, lines = _run(tmp_path, sm_free_port(), capsys, wait_bound=0)
    assert code == 1 and lines[-1].startswith("smoke failed: the UI did not answer on 127.0.0.1:")
    code, lines = _run(tmp_path, port, capsys, ao=_ao(tmp_path, fail="repo"))
    assert code == 1 and lines[-1] == "smoke failed: ao repo --json exited 2: boom: repo"
    # exit 0 is not enough: each read answers JSON (the module's docstring)
    code, lines = _run(tmp_path, port, capsys, ao=_ao(tmp_path, prose="promote"))
    assert code == 1 and lines[-1] == "smoke failed: ao promote status --json: its output is not JSON"


def sm_free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_reach_loads_are_told_and_a_refusal_fails_nothing(tmp_path, stub, capsys):
    port, _, _ = stub
    srv_reach = _Refusing()  # the route the person uses: the Org cut short, the Queue refused
    try:
        code, lines = _run(tmp_path, port, capsys, reach=srv_reach.url)
    finally:
        srv_reach.close()
    assert code == 0
    assert any(ln.startswith("reach Sessions / · 200") for ln in lines)
    assert any(ln.startswith("reach (fails nothing): Sessions /: IncompleteRead") for ln in lines)
    assert "reach (fails nothing): Queue /queue: status 403" in lines
    assert lines[-1].startswith("smoke passed; reach refused /: IncompleteRead")
    assert lines[-1].endswith(f"; reach refused /queue: status 403; {sm.SKIPPED}")


class _Refusing:
    """A reach route that cuts the Org's body short and refuses the Queue."""

    def __init__(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                ok = self.path != "/queue"
                self.send_response(200 if ok else 403)
                self.send_header("Content-Length", str(len(PAGE) + (100 if ok else 0)))
                self.end_headers()
                self.wfile.write(PAGE)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _venv(tmp_path: Path, rows: list[dict], code: int = 0) -> Path:
    """A stand-in smoke venv whose `python` prints the browser half's JSON lines."""
    v = tmp_path / "venv"
    (v / "bin").mkdir(parents=True)
    py = v / "bin" / "python"
    out = "".join(f"echo '{json.dumps(r)}'\n" for r in rows)
    py.write_text(f'#!/bin/sh\n[ "$2" = "--browser" ] || exit 9\n{out}exit {code}\n')
    py.chmod(0o755)
    return v


def test_the_browser_half_runs_under_the_smoke_venv_and_a_script_error_fails(tmp_path, stub, capsys):
    port, _, _ = stub
    ok = [{"page": p, "route": r, "error": None} for p, r in sm.PAGES]
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "a", ok))
    assert code == 0 and lines[-1] == "smoke passed" and "browser Queue /queue · ok" in lines
    bad = [*ok[:2], {"page": "Queue", "route": "/queue", "error": "script error: TypeError: x is undefined"}]
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "b", bad))
    assert code == 1 and lines[-1] == "smoke failed: Queue /queue: script error: TypeError: x is undefined"
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "c", ok[:1], code=4))
    assert code == 1 and lines[-1].startswith("smoke failed: the browser half exited 4")
    # a venv that cannot start a browser is the venv's fault, not the build's: skipped, failing nothing
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "d", [], code=sm.UNAVAILABLE))
    assert code == 0 and lines[-1] == "smoke passed; browser half skipped: the smoke venv cannot start a browser"
    # each load's line carries the browser half's DOM ready, and the judged one is held to the budget
    dom = [{**r, "dom": [1500, 1200] if r["route"] == "/queue" else [400, 300]} for r in ok]
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "e", dom))
    queue = [ln for ln in lines if ln.startswith("Queue /queue · ")]
    assert "· DOM ready 1.50 s ·" in queue[0] and "· DOM ready 1.20 s ·" in queue[1]
    over = "Queue over budget: DOM ready 1.20 s over 1 s — longest step render 250 ms"
    assert code == 0 and lines[-1] == f"smoke passed; {over}"


def test_the_shiftlead_yml_names_the_smoke():
    import yaml

    block = yaml.safe_load((SCRIPT.parent.parent / ".shiftlead.yml").read_text())["promote"]
    assert "scripts/smoke.py" in block["smoke"] and "shiftlead-venv/bin/python" in block["smoke"]
    with pytest.raises(SystemExit):
        sm.main(["--help"])


def test_setup_makes_the_venv_with_the_headless_shell_and_names_a_failed_step(tmp_path, monkeypatch, capsys):
    ran: list[list[str]] = []
    fail_at: list[int] = []

    def run(cmd, *a, **kw):
        ran.append(cmd)
        return types.SimpleNamespace(returncode=1 if len(ran) in fail_at else 0)

    monkeypatch.setattr(sm.subprocess, "run", run)
    assert sm.main(["--setup"]) == 0  # the CLI's own route, in SMOKE_VENV
    assert [c[1:3] for c in ran] == [["-m", "venv"], ["install", "-q"], ["-m", "playwright"]]
    assert ran[0][3] == str(sm.SMOKE_VENV) and ran[1][0] == str(sm.SMOKE_VENV / "bin" / "pip")
    assert ran[2][-3:] == ["install", "--only-shell", "chromium"]  # the headless shell, never the full browser
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"the smoke's browser half is set up in {sm.SMOKE_VENV}"
    ran.clear()
    fail_at.append(2)
    assert sm.setup(tmp_path / "v") == 1 and len(ran) == 2  # it stops at the failed step
    pip = tmp_path / "v" / "bin" / "pip"
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"setup failed at: {pip} install -q playwright"


def test_the_reach_url_is_read_from_settings_and_handed_to_the_smoke(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    settings = tmp_path / "settings.yml"
    assert sm.reach_url() is None  # no file
    settings.write_text("reach: {route: tailscale, url: 'https://home.example.ts.net/', allow: [paul]}\n")
    assert sm.reach_url() == "https://home.example.ts.net"
    got: dict = {}
    monkeypatch.setattr(sm, "smoke", lambda **kw: got.update(kw) or 0)
    monkeypatch.delenv("SHIFTLEAD_PROMOTE_SHA", raising=False)  # a smoke run by hand
    monkeypatch.delenv("SHIFTLEAD_PROMOTE_FROM", raising=False)
    assert sm.main([]) == 0 and got == {"reach": "https://home.example.ts.net", "sha": None, "frm": None}
    monkeypatch.setenv("SHIFTLEAD_PROMOTE_SHA", "a" * 40)  # the promote's: the running build is checked against it
    monkeypatch.setenv("SHIFTLEAD_PROMOTE_FROM", "b" * 40)  # and the reading before the install is the run's from's
    assert sm.main([]) == 0 and got["sha"] == "a" * 40 and got["frm"] == "b" * 40
    settings.write_text("reach: {route: tailscale, url: 'http://home.example.ts.net', allow: [paul]}\n")
    assert sm.reach_url() is None  # a malformed route: no reach loads, failing nothing
    settings.write_text("other: 1\n")
    assert sm.reach_url() is None


class _Page:
    """A fake Playwright page: `wide` is wider than its window, `script` fires its `pageerror` during the load, `never`
    times out every `goto`, `script-never` does both, `once` times out the first, `twice` the first two,
    `refused` raises another error. A timeout moves `clock`, where one is given, on by its bound."""

    clock = None

    def __init__(self, behave: dict[str, str], error: type, timeout: type):
        self.behave, self.error, self.timeout, self.handlers, self.loads = behave, error, timeout, {}, 0
        self.gotos = 0

    def add_init_script(self, script):
        assert script == sm.UNSEEN and not self.gotos  # before the page's first load (TD-3183)
        self.unseen = True

    def on(self, event, fn):
        self.handlers[event] = fn

    def goto(self, url, wait_until, timeout):
        self.route = "/" + url.split("://", 1)[1].partition("/")[2]
        b = self.behave.get(self.route)
        assert wait_until == "load" and timeout in (500, 20_000) and self.unseen
        if b in ("script", "script-never"):
            self.handlers["pageerror"](RuntimeError("TypeError: x is undefined\n    at app.js:1"))
        self.gotos += 1
        if b in ("never", "script-never") or (b == "once" and self.gotos == 1) or (b == "twice" and self.gotos <= 2):
            if self.clock:
                self.clock.now += timeout / 1000
            raise self.timeout("Timeout 500ms exceeded.\n=== logs ===")
        if b == "refused":
            raise self.error("net::ERR_CONNECTION_REFUSED at http://ui/\n=== logs ===")
        self.loads += 1

    def wait_for_function(self, script, timeout):
        assert script == sm.WHOLE and timeout == 500
        if self.behave.get(self.route) == "skipping":  # the Queue's mark never goes
            raise self.timeout("Timeout 500ms exceeded.")

    def set_viewport_size(self, size):
        self.at = size["width"]

    def evaluate(self, script):
        if script == sm.DOC_WIDTH:  # `wide` is a page whose document is never under 1139 px
            return max(self.at, 1139) if self.behave.get(self.route) == "wide" else self.at
        assert script == sm.DOM_READY
        return 300 if self.loads == 1 else 120  # the second load, its static files cached, is quicker

    def close(self):
        pass


def _verdicts(capsys) -> dict[str, dict]:
    """`browse`'s printed rows by route, its lines of widths left out."""
    rows = map(json.loads, capsys.readouterr().out.strip().splitlines())
    return {r["route"]: r for r in rows if "widths" not in r}


def _playwright(monkeypatch, behave: dict[str, str], launch_error: Exception | None = None) -> list[str]:
    """`playwright.sync_api` faked in `sys.modules`; returns the log of what was closed and stopped."""
    log: list[str] = []

    class Error(Exception):
        pass

    class TimeoutError(Error):  # noqa: A001 - Playwright's own name
        pass

    class Browser:
        def new_page(self):
            return _Page(behave, Error, TimeoutError)

        def close(self):
            log.append("browser closed")

    class Chromium:
        def launch(self):
            if launch_error:
                raise launch_error
            return Browser()

    class PW:
        chromium = Chromium()

        def stop(self):
            log.append("stopped")

    api = types.ModuleType("playwright.sync_api")
    api.Error = Error
    api.TimeoutError = TimeoutError
    api.sync_playwright = lambda: types.SimpleNamespace(start=PW)
    pkg = types.ModuleType("playwright")
    pkg.sync_api = api
    monkeypatch.setitem(sys.modules, "playwright", pkg)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    return log


def test_browse_reports_a_script_error_and_retries_a_load_that_never_fired(monkeypatch, capsys):
    """A `load` that does not fire is retried once a page, unless the HTTP half spent the retry (TD-2513)."""
    log = _playwright(
        monkeypatch,
        {"/inbox": "script", "/queue": "never", "/": "once", "/repo/shiftlead": "never", "/settings": "refused"},
    )
    assert sm.browse("http://ui", bound=0.5, pause=0, retried={"/repo/shiftlead"}) == 0
    rows = _verdicts(capsys)
    assert list(rows) == [r for _, r in sm.PAGES]
    assert rows["/inbox"]["error"] == "script error: TypeError: x is undefined" and not rows["/inbox"]["slow"]
    assert rows["/queue"]["error"] == "load never fired within 0.5 s, twice: Timeout 500ms exceeded."
    assert rows["/queue"]["slow"] and rows["/queue"]["retry"] is None and rows["/queue"]["dom"] == []
    assert rows["/"]["error"] is None and isinstance(rows["/"]["retry"], float)  # fired on its retry
    assert rows["/"]["dom"] == [300, 120]  # its two loads, in one page
    assert rows["/repo/shiftlead"]["error"] == "load never fired within 0.5 s: Timeout 500ms exceeded."
    assert rows["/repo/shiftlead"]["slow"]  # its retry spent by the HTTP half: not tried again
    assert rows["/settings"]["error"] == "load failed: net::ERR_CONNECTION_REFUSED at http://ui/"
    assert not rows["/settings"]["slow"]  # another error is no slowness: never retried
    assert log == ["browser closed", "stopped"]


def test_browse_reads_the_documents_width_at_six_windows_with_no_load_of_its_own(monkeypatch, capsys):
    """design §6 *This repo's smoke*, *It tells of a page wider than its window* (TD-3170): after a page's second load,
    on a line of its own; none for a page that did not load, and none in the reading before the install."""
    _playwright(monkeypatch, {"/": "wide", "/settings": "refused"})
    assert sm.browse("http://ui", bound=0.5, pause=0) == 0
    rows = [json.loads(ln) for ln in capsys.readouterr().out.strip().splitlines()]
    assert [r["route"] for r in rows if "widths" not in r] == [r for _, r in sm.PAGES]
    widths = {r["route"]: r["widths"] for r in rows if "widths" in r}
    assert widths["/"] == {"1440": 1440, "1101": 1139, "820": 1139, "721": 1139, "390": 1139, "360": 1139}
    assert widths["/queue"] == {str(w): w for w in sm.WIDTHS} and "/settings" not in widths
    assert rows[0]["dom"] == [300, 120]  # two loads, as ever
    assert sm.browse("http://ui", bound=0.5, pause=0, once=True) == 0
    assert "widths" not in capsys.readouterr().out


def test_browse_reads_no_width_of_a_page_that_is_never_laid_out_whole(monkeypatch, capsys):
    """TD-4495: a card still skipped clips what sticks out of it, so such a reading would pass; it is told instead."""
    _playwright(monkeypatch, {"/queue": "skipping"})
    assert sm.browse("http://ui", bound=0.5, pause=0) == 0
    rows = [json.loads(ln) for ln in capsys.readouterr().out.strip().splitlines()]
    (row,) = [r for r in rows if "widths" in r and r["route"] == "/queue"]
    assert row["widths"] is None
    assert sm.too_wide(row) == f"{row['page']} /queue widths not read: the page was not laid out whole"


def test_a_page_wider_than_its_window_is_told_with_each_width_and_fails_nothing(tmp_path, stub, capsys):
    port, _, _ = stub
    assert sm.WIDTHS == (1440, 1101, 820, 721, 390, 360)
    fits = {str(w): w for w in sm.WIDTHS}
    wide = {"/": fits | {"1101": 1139, "820": 1139, "721": 1139}, "/settings": fits | {"721": 774}}
    rows = []
    for page, route in sm.PAGES:
        rows += [{"page": page, "route": route, "error": None}]
        rows += [{"page": page, "route": route, "widths": wide.get(route, fits)}]
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "a", rows))
    assert code == 0 and lines[-1] == (
        "smoke passed; Sessions / wider than the window at 1101 px (1139 px), 820 px (1139 px), 721 px (1139 px)"
        "; Settings /settings wider than the window at 721 px (774 px)"
    )
    assert len([ln for ln in lines if ln.startswith("browser ")]) == len(sm.PAGES)  # a line a page, as before


def test_browse_reports_a_script_error_on_a_page_whose_load_also_never_fires(monkeypatch, capsys):
    """design §6 *The smoke* (TD-2989): an uncaught script error is the build's and fails at once, even where the
    page's `load` never fires either: it is never reported as mere slowness, retried or spent."""
    _playwright(monkeypatch, {"/inbox": "script-never", "/queue": "script-never"})
    assert sm.browse("http://ui", bound=0.5, pause=0, retried={"/queue"}) == 0
    rows = _verdicts(capsys)
    for route in ("/inbox", "/queue"):  # retried and failed twice; its retry spent by the HTTP half
        assert rows[route]["error"] == "script error: TypeError: x is undefined", route
        assert rows[route]["slow"] is False, route


# A page that says whether it is looked at as `app.js` does: on its event stream at open, and on its count read. Its
# `load` waits for `/held`, which the server answers once this load has said both.
LOOKED_AT = """<!doctype html><html><head><script src=/kept.js></script></head><body><script>
const n = Math.random(), seen = () => document.visibilityState === "visible";
const ws = new WebSocket(`ws://${location.host}/events?n=${n}`);
ws.onopen = () => ws.send(JSON.stringify({ visible: seen(), hidden: document.hidden }));
fetch(`/api/person/inbox?counts=1${seen() ? "&watching=1" : ""}&n=${n}`);
const held = new Image(); held.src = `/held?n=${n}`; document.body.append(held);
</script></body></html>
"""


@pytest.fixture
def looked_at():
    """A server of `LOOKED_AT` on every page; yields its address, what each stream said, each count read's query and
    each request of the script the pages keep in the browser's cache."""
    app = FastAPI()
    said: dict[str, dict] = {}
    counts: dict[str, str] = {}
    kept: list[str] = []

    @app.websocket("/events")
    async def events(ws: WebSocket):
        await ws.accept()
        async for text in ws.iter_text():
            said[ws.query_params["n"]] = json.loads(text)

    @app.get("/api/person/inbox")
    async def inbox(request: Request):
        counts[request.query_params["n"]] = request.url.query
        return {}

    @app.get("/held")
    async def held(n: str):
        for _ in range(1000):
            if n in said and n in counts:
                break
            await asyncio.sleep(0.01)
        return Response(status_code=204)

    @app.get("/kept.js")
    async def script():
        kept.append("asked")
        return Response("", media_type="text/javascript", headers={"Cache-Control": "max-age=600"})

    @app.get("/{route:path}")
    async def page(route: str):
        return HTMLResponse(LOOKED_AT)

    sock = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{sock.getsockname()[1]}", said, counts, kept
    server.should_exit = True
    t.join(10)
    sock.close()


@pytest.mark.integration
@pytest.mark.parametrize("once", [False, True])
def test_no_page_tells_the_home_that_the_person_is_looking(looked_at, browser_python, once):
    """design §6 *This repo's smoke*, *It never tells the home that the person is looking* (TD-3183): the smoke's
    browser half and the reading's before the install, in a real browser. Each load opens its stream and asks its
    count, and says on both that it is hidden; the second load still has the first's cache."""
    url, said, counts, kept = looked_at
    argv = [browser_python, str(SCRIPT), "--browser", url, *(["--once"] if once else [])]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    rows = [r for r in map(json.loads, p.stdout.splitlines()) if "widths" not in r]
    assert p.returncode == 0 and [r["error"] for r in rows] == [None] * len(sm.PAGES), p.stdout + p.stderr
    loads = len(sm.PAGES) * (1 if once else 2)
    assert list(said.values()) == [{"visible": False, "hidden": True}] * loads
    assert sorted(counts.values()) == sorted(f"counts=1&n={n}" for n in said)
    assert len(kept) == len(sm.PAGES)  # once a page: its second load reads it from the cache


def test_browse_that_cannot_launch_is_unavailable_with_its_first_line(monkeypatch, capsys):
    _playwright(monkeypatch, {}, launch_error=RuntimeError("Executable doesn't exist at /x/chrome\nmore"))
    assert sm.browse("http://ui") == sm.UNAVAILABLE
    out = capsys.readouterr()
    assert out.out == "" and out.err.strip() == "RuntimeError: Executable doesn't exist at /x/chrome"


def test_the_running_build_must_be_the_promoted_commit(tmp_path, stub, capsys):
    """design §6 *The smoke* (TD-1041): `check` reads the installed copy, so a run that installed and then
    failed its restart leaves the old units serving; the smoke compares the running build."""
    sha, other = "a" * 40, "b" * 40

    def read(commit):
        return {"status": "", "build": {"built_from": {"commit": commit}}}

    assert sm.build_check(sha, read(sha)) == "running build aaaaaaa is the promoted one"
    assert sm.build_check(None, read(other)).startswith("build check skipped: no SHIFTLEAD_PROMOTE_SHA")
    for got, why in (
        (read(other), "running build bbbbbbb is not the promoted aaaaaaa"),
        (read(sha[:7]), "running build aaaaaaa is not the promoted aaaaaaa"),  # the full commit, never a prefix
        ({"status": "", "build": None}, "running build unknown"),
        (read(None), "running build unknown"),
        (None, "running build unknown"),
    ):
        with pytest.raises(sm.Failed, match=f"^{why}$"):
            sm.build_check(sha, got)
    port, _, _ = stub
    code, lines = _run(tmp_path, port, capsys, sha=sha)  # the stub `ao` answers no build
    assert code == 1 and lines[-1] == "smoke failed: running build unknown"


# TD-2513 (design §6 *This repo's smoke*, built by TD-2919): a slow load is retried, then judged against the reading
# before the install; the units say whether the smoke can judge at all; the deadline never passes what it leaves.

FROM, SHA = "f" * 40, "a" * 40


def _before(tmp_path: Path, loads: dict | None = None, ao: dict | None = None, frm: str = FROM) -> Path:
    """The reading before the install, as `--before` writes it."""
    f = tmp_path / sm.BEFORE_FILE
    f.write_text(json.dumps({"from": frm, "at": "2026-12-04T00:00:00+00:00", "loads": loads or {}, "ao": ao or {}}))
    return f


def test_the_constants_are_the_designs():
    assert (sm.RETRY_PAUSE, sm.DEADLINE, sm.UNITS_BOUND, sm.AO_BOUND) == (15.0, 480.0, 10.0, 60.0)
    assert sm.browser_timeout() == 765.0  # 5 × (2 × 20 + 15 + 20) + 2 × 3 × (2 × 20 + 5 + 10) + 60
    from sessionorc import promote

    assert sm.NO_VERDICT == promote.SMOKE_NO_VERDICT == 75


def test_a_slow_page_answered_on_its_retry_passes_and_is_told(tmp_path, stub, capsys):
    port, b, seen = stub
    b["/queue"] = [0.8]
    code, lines = _run(tmp_path, port, capsys, bound=0.5)
    assert code == 0, lines[-1]
    told = [t for t in lines[-1].split("; ") if "slow once" in t]
    assert len(told) == 1 and re.fullmatch(r"Queue /queue slow once: answered in \d+\.\d s on its retry", told[0])
    assert seen.count("/queue") == 3  # the slow load, its retry, the judged load


def test_the_run_hands_the_browser_half_the_routes_whose_retry_the_http_half_spent(tmp_path, stub, capsys, monkeypatch):
    """design §6 *A slow load is not yet a broken one*: one retry a page across both halves (TD-2988). A route slow
    once over HTTP reaches the browser half's command as spent, and the child's own parse hands it to `browse`."""
    port, b, _ = stub
    b["/queue"] = [0.8]  # slow once over HTTP: its retry spent there
    argv = tmp_path / "argv"
    v = tmp_path / "venv"
    (v / "bin").mkdir(parents=True)
    ok = "".join(f"echo '{json.dumps({'page': p, 'route': r, 'error': None})}'\n" for p, r in sm.PAGES)
    py = v / "bin" / "python"
    py.write_text(f'#!/bin/sh\n[ "$2" = "--browser" ] || exit 9\nprintf "%s\\n" "$@" > {argv}\n{ok}exit 0\n')
    py.chmod(0o755)
    code, lines = _run(tmp_path, port, capsys, venv=v, bound=0.5)
    assert code == 0, lines[-1]
    args = argv.read_text().splitlines()
    assert args[args.index("--retried") + 1] == "/queue"
    got = {}
    monkeypatch.setattr(
        sm, "browse", lambda base, bound, pause, retried, once, settle, tasks_left: got.update(retried=retried) or 0
    )
    assert sm.main(args[1:]) == 0 and got["retried"] == {"/queue"}
    # a run with no slow load hands an empty set, and the child reads it as none spent; at the live bound, so a page
    # the loaded machine slows past half a second spends no retry (TD-3337)
    b.pop("/queue")
    b["/repo/shiftlead"] = [0.8]  # the machine's load, slower than the first run's bound
    code, lines = _run(tmp_path, port, capsys, venv=v, bound=sm.PAGE_BOUND)
    assert code == 0, lines[-1]
    args = argv.read_text().splitlines()
    assert sm.main(args[1:]) == 0 and got["retried"] == set()


def test_a_page_slow_before_and_after_the_install_passes_and_is_told_with_the_load(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/queue"] = [0.8, 0.8]
    _before(tmp_path, loads={"/": 0.1, "/queue": None})
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM)
    assert code == 0, lines[-1]
    assert f"Queue /queue slow, as before the install (no answer within 0.5 s) — {LOAD}" in lines[-1].split("; ")
    assert lines[0] == "a reading before the install"
    b["/queue"] = 0.8  # every load: its judged load is slow too, and told once on the last line
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM)
    assert code == 0 and sum("Queue /queue slow, as before" in t for t in lines[-1].split("; ")) == 1


def test_a_page_answered_before_the_install_and_hung_after_fails(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/queue"] = [0.8, 0.8]
    _before(tmp_path, loads={"/queue": 12.0})
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM)
    assert code == 1
    assert lines[-1] == f"smoke failed: Queue /queue: no answer within 0.5 s, twice; 12.0 s before the install — {LOAD}"


@pytest.mark.parametrize("frm", [None, SHA, "e" * 40])
def test_no_reading_where_from_is_empty_or_the_commit_itself_or_another_so_a_hung_page_fails(
    tmp_path, stub, capsys, frm
):
    """A build compared with itself would pass its own hung page; a file of another `from` is a smoke run by hand."""
    port, b, _ = stub
    b["/queue"] = [0.8, 0.8]
    _before(tmp_path, loads={"/queue": None}, frm=SHA if frm in (None, SHA) else FROM)
    code, lines = _run(
        tmp_path, port, capsys, bound=0.5, frm=frm, sha=SHA, ao=_ao(tmp_path, plan={"service": [f"build:{SHA}"]})
    )
    assert code == 1
    assert (
        lines[-1]
        == f"smoke failed: Queue /queue: no answer within 0.5 s, twice; no reading before the install — {LOAD}"
    )


def test_a_page_whose_retry_passed_and_whose_later_load_is_slow_is_judged_against_the_reading(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/queue"] = [0.8, None, 0.8]  # slow, its retry answers, then the judged load is slow with the retry spent
    _before(tmp_path, loads={"/queue": None})
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM)
    assert code == 0, lines[-1]
    told = lines[-1].split("; ")
    assert any(t.startswith("Queue /queue slow once:") for t in told)
    assert f"Queue /queue slow, as before the install (no answer within 0.5 s) — {LOAD}" in told
    b["/queue"] = [0.8, None, 0.8]
    _before(tmp_path, loads={"/queue": 3.5})
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM)
    assert code == 1
    want = (
        f"smoke failed: Queue /queue: no answer within 0.5 s, again, its retry spent; 3.5 s before the install — {LOAD}"
    )
    assert lines[-1] == want


def test_the_build_read_comes_first_and_is_retried_where_its_json_has_no_build(tmp_path, stub, capsys):
    port, _, seen = stub
    ao = _ao(tmp_path, plan={"service": ["ok", f"build:{SHA}"]})
    code, lines = _run(tmp_path, port, capsys, sha=SHA, ao=ao)
    assert code == 0, lines[-1]
    log = (tmp_path / "ao.log").read_text().splitlines()
    assert log == ["service status --json"] * 2 + ["status --json", "repo --json", "promote status --json"]
    assert "running build aaaaaaa is the promoted one" in lines
    ao = _ao(tmp_path, plan={"service": ["b" * 40 and f"build:{'b' * 40}"]})
    code, lines = _run(tmp_path, port, capsys, sha=SHA, ao=ao)
    assert code == 1 and lines[-1] == "smoke failed: running build bbbbbbb is not the promoted aaaaaaa"  # at once


def test_a_build_read_that_does_not_answer_unanswered_before_too_cannot_judge_and_never_passes(tmp_path, stub, capsys):
    port, _, seen = stub
    _before(tmp_path, ao={"ao service status --json": None})
    ao = _ao(tmp_path, plan={"service": ["hang", "hang"]})
    code, lines = _run(tmp_path, port, capsys, sha=SHA, frm=FROM, ao=ao, ao_bound=0.3)
    assert code == sm.NO_VERDICT
    read = "ao service status --json: no answer within 0.3 s, twice"
    want = f"smoke could not judge: running build unknown — {read} — {LOAD}"
    assert lines[-1] == want
    assert seen == []  # before any page
    # answered before the install, or no reading of it: it fails, naming the running build unknown
    for reading, at in (
        ({"ao service status --json": 0.4}, "0.4 s before the install"),
        ({}, "no reading before the install"),
    ):
        _before(tmp_path, ao=reading)
        ao = _ao(tmp_path, plan={"service": ["hang", "hang"]})
        code, lines = _run(tmp_path, port, capsys, sha=SHA, frm=FROM, ao=ao, ao_bound=0.3)
        assert code == 1
        assert lines[-1] == (f"smoke failed: running build unknown — {read}; {at} — {LOAD}")


def test_an_ao_read_slow_once_passes_and_slow_twice_is_judged_as_a_page_is(tmp_path, stub, capsys):
    port, _, _ = stub
    code, lines = _run(tmp_path, port, capsys, ao=_ao(tmp_path, plan={"repo": ["hang"]}), ao_bound=ANSWER)
    assert code == 0 and any(t.startswith("ao repo --json slow once: answered in") for t in lines[-1].split("; "))
    _before(tmp_path, ao={"ao repo --json": None})
    ao = _ao(tmp_path, plan={"repo": ["hang", "hang"]})
    code, lines = _run(tmp_path, port, capsys, ao=ao, ao_bound=ANSWER, frm=FROM)
    assert code == 0
    assert f"ao repo --json slow, as before the install (no answer within {ANSWER:g} s) — {LOAD}" in lines[-1].split(
        "; "
    )


def test_ao_exiting_3_twice_with_both_units_active_fails_and_with_the_agent_stopped_by_hand_cannot_judge(
    tmp_path, stub, capsys
):
    port, _, _ = stub
    ao = _ao(tmp_path, plan={"status": ["down", "down"]})
    code, lines = _run(tmp_path, port, capsys, ao=ao)
    assert code == 1
    assert lines[-1] == f"smoke failed: ao status --json exited 3: the host agent is not answering, twice — {LOAD}"
    ao = _ao(tmp_path, plan={"status": ["down", "down"]})
    stopped = _systemctl(tmp_path, agent={"ActiveState": "inactive", "Result": "success"})
    code, lines = _run(tmp_path, port, capsys, ao=ao, systemctl=stopped)
    assert code == sm.NO_VERDICT and lines[-1] == "smoke could not judge: the host agent was stopped by hand"
    # exit 3 once is retried, and its answer passes
    code, lines = _run(tmp_path, port, capsys, ao=_ao(tmp_path, plan={"status": ["down"]}))
    assert code == 0


def test_the_uis_port_unanswered_with_the_ui_stopped_by_hand_cannot_judge(tmp_path, capsys):
    stopped = _systemctl(tmp_path, ui={"ActiveState": "inactive", "Result": "success"})
    code, lines = _run(tmp_path, sm_free_port(), capsys, wait_bound=0, systemctl=stopped)
    assert code == sm.NO_VERDICT and lines[-1] == "smoke could not judge: the UI was stopped by hand"
    code, lines = _run(tmp_path, sm_free_port(), capsys, wait_bound=0)  # both active: the build's
    assert code == 1 and lines[-1].startswith("smoke failed: the UI did not answer on") and lines[-1].endswith(LOAD)


@pytest.mark.parametrize(
    ("agent", "said"),
    [
        (
            {"LoadState": "not-found", "ActiveState": "inactive", "Result": "success"},
            "the host agent is not loaded (not-found)",
        ),
        ({"ActiveState": "failed", "Result": "exit-code"}, "the host agent failed (Result=exit-code)"),
        ({"ActiveState": "activating", "Result": "exit-code"}, "the host agent is restarting (activating)"),
        (
            {"ActiveState": "failed", "Result": "oom-kill"},
            "the host agent was killed out of memory (Result=oom-kill, failed)",
        ),
    ],
)
def test_a_unit_down_by_itself_fails_naming_its_state(tmp_path, stub, capsys, agent, said):
    port, b, _ = stub
    b["/queue"] = 500
    code, lines = _run(tmp_path, port, capsys, systemctl=_systemctl(tmp_path, agent=agent))
    assert code == 1 and lines[-1] == f"smoke failed: Queue /queue: status 500 — {said}"
    # a slow page told as before the install fails too where a unit is down by itself
    b["/queue"] = [0.8, 0.8]
    _before(tmp_path, loads={"/queue": None})
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM, systemctl=_systemctl(tmp_path, agent=agent))
    assert (
        code == 1
        and lines[-1].startswith("smoke failed: Queue /queue slow, as before the install")
        and said in lines[-1]
    )


def test_unreadable_and_hanging_units_change_no_verdict(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/queue"] = 500
    nobus = _systemctl(tmp_path, how="nobus")
    code, lines = _run(tmp_path, port, capsys, systemctl=nobus)
    bus = "systemctl exited 1: Failed to connect to bus: No medium found"
    want = f"smoke failed: Queue /queue: status 500 — units not read: {bus}"
    assert code == 1 and lines[-1] == want
    code, lines = _run(tmp_path, port, capsys, systemctl=str(tmp_path / "no-systemctl"))
    assert code == 1 and lines[-1].startswith("smoke failed: Queue /queue: status 500 — units not read: no systemctl")
    # a slow page told as before stays told, and a call with no answer is the last one made
    b["/queue"] = [0.8, 0.8]
    b["/settings"] = [0.8, 0.8]
    _before(tmp_path, loads={"/queue": None, "/settings": None})
    hang = _systemctl(tmp_path, how="hang")
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM, systemctl=hang, units_bound=0.2)
    assert code == 0, lines[-1]
    told = [t for t in lines[-1].split("; ") if "as before the install" in t]
    said = "units not read: no answer within 0.2 s — host: load 14.2 on 4 CPUs, swap 3.0 GB used"  # no agent memory
    assert told == [
        f"Queue /queue slow, as before the install (no answer within 0.5 s) — {said}",
        f"Settings /settings slow, as before the install (no answer within 0.5 s) — {said}",
    ]
    assert len((tmp_path / "sysd" / "log").read_text().splitlines()) == 1


def test_the_hosts_load_drops_each_part_it_cannot_read(tmp_path):
    proc = _proc(tmp_path)
    units = {"shiftlead-agent.service": {"MemoryCurrent": str(2**30), "MemoryMax": "infinity"}}
    assert sm.host_load(proc, 4, units) == "host: load 14.2 on 4 CPUs, swap 3.0 GB used"
    assert sm.host_load(tmp_path / "none", None, None) == ""
    assert sm.host_load(tmp_path / "none", 2, {"shiftlead-agent.service": AGENT_MEM}) == "host: agent 7.9 of 8 GB"


def test_a_deadline_after_an_excused_page_cannot_judge(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/"] = [1.6, 1.6]  # its load and its retry slow, told as before; its judged load would end past the deadline
    _before(tmp_path, loads={"/": None})
    code, lines = _run(tmp_path, port, capsys, bound=1.0, frm=FROM, deadline=3.0)
    assert code == sm.NO_VERDICT
    assert lines[-1].startswith(
        "smoke could not judge: not reached by the deadline: Sessions, Inbox, Queue, Repo, Settings"
    )
    assert lines[-1].endswith(f"ao promote status --json, ao service status --json — {LOAD}")
    assert f"told: Sessions / slow, as before the install (no answer within 1 s) — {LOAD}" in lines


def test_a_deadline_after_loads_that_passed_on_their_retry_cannot_judge(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/"] = [1.6, 0.8]  # slow, then answered on its retry; the judged load would end past the deadline
    code, lines = _run(tmp_path, port, capsys, bound=1.0, deadline=2.8)
    assert code == sm.NO_VERDICT and lines[-1].startswith(
        "smoke could not judge: not reached by the deadline: Sessions,"
    )
    assert any(ln.startswith("told: Sessions / slow once: answered in") for ln in lines)


def test_a_deadline_after_only_excused_reads_cannot_judge(tmp_path, stub, capsys):
    port, _, _ = stub
    _before(tmp_path, ao={"ao status --json": None})
    ao = _ao(tmp_path, plan={"status": ["hang", "hang"]})
    code, lines = _run(tmp_path, port, capsys, frm=FROM, ao=ao, ao_bound=1.0, deadline=2.9, bound=0.1)
    assert code == sm.NO_VERDICT
    assert lines[-1] == (
        "smoke could not judge: not reached by the deadline: ao repo --json, ao promote status --json, "
        f"ao service status --json — {LOAD}"
    )
    assert any(ln.startswith("told: ao status --json slow, as before the install") for ln in lines)


def test_a_retry_the_deadline_leaves_no_room_for_is_unreached(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/"] = [1.6]  # its first load fits; its retry, 1.05 s on from the bound at the earliest, does not
    code, lines = _run(tmp_path, port, capsys, bound=1.0, deadline=2.0)
    assert code == sm.NO_VERDICT and "not reached by the deadline: Sessions (its retry), Inbox, Queue," in lines[-1]


def test_a_reach_pair_the_deadline_leaves_no_room_for_is_never_loaded(tmp_path, stub, capsys):
    """Each page fits its bound; the reach pair, two bounds, does not: neither reach load starts (TD-2986)."""
    port, _, _ = stub
    srv_reach = _Refusing()
    try:
        code, lines = _run(tmp_path, port, capsys, reach=srv_reach.url, bound=3.0, ao_bound=0.3, deadline=5.0)
    finally:
        srv_reach.close()
    assert code == sm.NO_VERDICT and not any(ln.startswith("reach") for ln in lines)
    assert lines[-1].startswith("smoke could not judge: not reached by the deadline: reach, ao status --json, ")


def test_a_browser_half_the_deadline_leaves_less_than_a_bound_for_is_never_started(
    tmp_path, stub, clock, monkeypatch, capsys
):
    """The Settings page's judged load leaves less than one bound: the stand-in browser is never run (TD-2986)."""
    port, _, seen = stub
    real = sm.timed_fetch

    def timed_fetch(base, page, route, bound):
        got = real(base, page, route, bound)
        if seen.count("/settings") == 2:  # its judged load, the last page's: within its bound of 30 s, and after it
            clock.now = 22.0  # 28 s of the deadline's 50 are left, room for each `ao` read and not for the browser
        return got

    monkeypatch.setattr(sm, "timed_fetch", timed_fetch)
    v = tmp_path / "venv"
    (v / "bin").mkdir(parents=True)
    (v / "bin" / "python").write_text(f"#!/bin/sh\ntouch {tmp_path}/started\n")
    (v / "bin" / "python").chmod(0o755)
    code, lines = _run(tmp_path, port, capsys, venv=v, bound=30.0, ao_bound=15.0, deadline=50.0)
    assert not (tmp_path / "started").exists()
    assert len((tmp_path / "ao.log").read_text().splitlines()) == len(sm.AO_READS)  # every read was reached
    assert code == sm.NO_VERDICT
    assert lines[-1].startswith("smoke could not judge: not reached by the deadline: the browser half")


def test_an_ao_retry_the_deadline_leaves_no_room_for_sleeps_no_pause(tmp_path, stub, clock, capsys):
    port, _, _ = stub
    ao = _ao(tmp_path, plan={"status": ["hang"]})
    code, lines = _run(tmp_path, port, capsys, ao=ao, ao_bound=0.5, pause=50.0, deadline=30.0, bound=20.0)
    assert clock.slept == []  # the pause before a retry that cannot fit is never slept
    assert code == sm.NO_VERDICT and "not reached by the deadline: ao status --json (its retry), " in lines[-1]


FAILED_AGENT = {"ActiveState": "failed", "Result": "exit-code"}


def test_a_smoke_that_cannot_judge_fails_where_a_unit_is_down_by_itself(tmp_path, stub, capsys):
    """The deadline, or a build read unanswered before and after: no verdict with the units up, a failure naming
    the unit where one is down by itself (design §6 *What the host agent not answering means*)."""
    port, b, _ = stub
    failed = "the host agent failed (Result=exit-code)"
    b["/"] = [1.6]  # its retry does not fit the deadline: unreached, with nothing told first
    sysd = _systemctl(tmp_path, agent=FAILED_AGENT)
    code, lines = _run(tmp_path, port, capsys, bound=1.0, deadline=2.0, systemctl=sysd)
    assert code == 1
    assert lines[-1].startswith("smoke failed: not reached by the deadline: Sessions (its retry), Inbox, Queue,")
    assert lines[-1].endswith(f" — {failed} — {LOAD}")
    _before(tmp_path, ao={"ao service status --json": None})
    ao = _ao(tmp_path, plan={"service": ["hang", "hang"]})
    code, lines = _run(tmp_path, port, capsys, sha=SHA, frm=FROM, ao=ao, ao_bound=0.3, systemctl=sysd)
    assert code == 1
    read = "ao service status --json: no answer within 0.3 s, twice"
    assert lines[-1] == f"smoke failed: running build unknown — {read} — {failed} — {LOAD}"


def _sleepy_venv(tmp_path: Path, rows: list[dict], sleep: float) -> Path:
    """A smoke venv whose browser half reports `rows`, then hangs."""
    v = tmp_path / "venv"
    (v / "bin").mkdir(parents=True)
    py = v / "bin" / "python"
    out = "".join(f"echo '{json.dumps(r)}'\n" for r in rows)
    py.write_text(f'#!/bin/sh\n[ "$2" = "--browser" ] || exit 9\n{out}exec sleep {sleep}\n')
    py.chmod(0o755)
    return v


def test_a_browser_half_cut_short_by_the_deadline_keeps_its_script_error_and_leaves_the_rest_unreached(
    tmp_path, stub, capsys
):
    port, _, _ = stub
    bad = [{"page": "Sessions", "route": "/", "error": "script error: TypeError: x", "dom": [], "slow": False}]
    kw = {"deadline": 3.0 + 2 * ANSWER, "bound": 0.5, "ao_bound": ANSWER}  # room for four reads that start slowly
    code, lines = _run(tmp_path, port, capsys, venv=_sleepy_venv(tmp_path / "a", bad, 30), **kw)
    assert code == 1 and lines[-1] == "smoke failed: Sessions /: script error: TypeError: x"
    ok = [{"page": "Sessions", "route": "/", "error": None, "dom": [100, 90], "slow": False}]
    code, lines = _run(tmp_path, port, capsys, venv=_sleepy_venv(tmp_path / "b", ok, 30), **kw)
    assert code == sm.NO_VERDICT
    assert lines[-1] == (
        "smoke could not judge: not reached by the deadline: the browser half's Inbox, the browser half's Queue, "
        f"the browser half's Repo, the browser half's Settings — {LOAD}"
    )


def test_a_browser_half_outlasting_its_uncut_timeout_fails(tmp_path, stub, capsys, monkeypatch):
    port, _, _ = stub
    monkeypatch.setattr(sm, "BROWSER_SLACK", 0.0)
    monkeypatch.setattr(sm.smoke_tasks, "WINDOW", 0.0)
    monkeypatch.setattr(sm.smoke_tasks, "READS", 0)  # uncut: 5 × (3 × 0.1 + 0.05) = 1.75 s
    code, lines = _run(tmp_path, port, capsys, venv=_sleepy_venv(tmp_path, [], 30), bound=0.1)
    assert code == 1 and lines[-1].startswith("smoke failed: the browser half did not finish")


def test_a_browser_load_that_never_fires_is_judged_against_the_routes_browser_reading(tmp_path, stub, capsys):
    """design §6 *A browser `load` is judged like against like* (TD-3096, built by TD-3099): the reading's browser
    load of the route alone decides where it has one; only where it has none does the HTTP load."""
    port, _, _ = stub
    slow = [
        {"page": "Queue", "route": "/queue", "error": "load never fired within 20 s, twice: T", "dom": [], "slow": True}
    ]
    told = f"Queue /queue slow, as before the install (its load did not fire within 20 s) — {LOAD}"
    failed = "smoke failed: Queue /queue: its load did not fire within 20 s, twice; {at} — " + LOAD
    cases = [  # (the reading's HTTP loads, its browser loads or None for no `browser` key, the verdict)
        ({"/queue": 2.0}, {"/queue": None}, told),  # the old build's load never fired either: told
        ({"/queue": None}, None, told),  # no browser reading, and its HTML did not come: told
        ({"/queue": 2.0}, {"/queue": 14.2}, failed.format(at="14.2 s before the install")),
        ({"/queue": None}, {"/queue": 14.2}, failed.format(at="14.2 s before the install")),  # browser decides
        ({"/queue": 2.0}, {}, failed.format(at="no browser reading before the install")),  # the route left out
        ({"/queue": 2.0}, None, failed.format(at="no browser reading before the install")),  # no browser key
        ({}, None, failed.format(at="no browser reading before the install")),  # no reading of the route at all
    ]
    for n, (loads, browser, verdict) in enumerate(cases):
        f = _before(tmp_path, loads=loads)
        if browser is not None:
            f.write_text(json.dumps(json.loads(f.read_text()) | {"browser": browser}))
        code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / str(n), slow), frm=FROM)
        if verdict is told:
            assert code == 0 and told in lines[-1].split("; "), (loads, browser, lines[-1])
        else:
            assert code == 1 and lines[-1] == verdict, (loads, browser, lines[-1])
    # no reading before the install at all: as before this
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "none", slow))
    assert code == 1 and lines[-1] == failed.format(at="no reading before the install")
    fired = [{"page": "Queue", "route": "/queue", "error": None, "dom": [1, 1], "slow": False, "retry": 4.2}]
    code, lines = _run(tmp_path, port, capsys, venv=_venv(tmp_path / "c", fired))
    assert code == 0 and "Queue /queue slow once: its load fired in 4.2 s on its retry" in lines[-1].split("; ")


def _once_venv(tmp_path: Path, rows: list[dict], code: int = 0, sleep: float = 0) -> Path:
    """A stand-in smoke venv for `--before`'s browser half: answers only `--browser … --once`, printing `rows`."""
    v = tmp_path / "venv"
    (v / "bin").mkdir(parents=True)
    py = v / "bin" / "python"
    out = "".join(f"echo '{json.dumps(r)}'\n" for r in rows)
    hang = f"exec sleep {sleep}\n" if sleep else ""
    py.write_text(
        f'#!/bin/sh\n[ "$2" = "--browser" ] || exit 9\ncase "$*" in *--once*) ;; *) exit 8;; esac\n'
        f'{out}[ -n "$SMOKE_ERR" ] && echo "$SMOKE_ERR" >&2\n{hang}exit {code}\n'
    )
    py.chmod(0o755)
    return v


def test_before_writes_the_browser_reading_and_none_where_the_venv_is_absent(tmp_path, stub, capsys, monkeypatch):
    """design §6 *Its browser half* (TD-3096, built by TD-3099): seconds where `load` fired, null where it did not,
    the route left out where the load failed another way or a script error was caught; no key without a venv."""
    port, _, _ = stub
    rows = [
        {"page": "Sessions", "route": "/", "error": None, "load": 1.234, "slow": False},
        {"page": "Inbox", "route": "/inbox", "error": "load never fired within 0.5 s: T", "load": None, "slow": True},
        {"page": "Queue", "route": "/queue", "error": "script error: TypeError: x", "load": None, "slow": False},
        {"page": "Repo", "route": "/repo/shiftlead", "error": "load failed: net::ERR", "load": None, "slow": False},
        {"page": "Settings", "route": "/settings", "error": None, "load": 0.5, "slow": False},
    ]
    out, unit, ao = tmp_path / "r.json", _unit(tmp_path, port), _ao(tmp_path)
    kw = {"unit": unit, "ao": ao, "frm": FROM, "sha": SHA, "out": out, "bound": 0.5, "ao_bound": 0.3}
    assert sm.before(venv=_once_venv(tmp_path / "a", rows), **kw) == 0
    r = json.loads(out.read_text())
    assert set(r) == {"from", "at", "loads", "ao", "browser"}
    assert r["browser"] == {"/": 1.23, "/inbox": None, "/settings": 0.5}
    lines = capsys.readouterr().out.strip().splitlines()
    assert "before browser Sessions / · 1.2 s" in lines
    assert "before browser Inbox /inbox · load never fired within 0.5 s: T" in lines
    assert "before browser Queue /queue · script error: TypeError: x" in lines
    # the smoke then takes it: the browser reading kept, a malformed one read as none
    assert sm.reading(FROM, SHA, out)["browser"] == r["browser"]
    out.write_text(json.dumps(r | {"browser": ["x"]}))
    assert sm.reading(FROM, SHA, out)["browser"] == {}
    # no smoke venv: no browser key, and the log says why
    assert sm.before(venv=tmp_path / "no-venv", **kw) == 0
    assert "browser" not in json.loads(out.read_text())
    assert f"before: {sm.SKIPPED}" in capsys.readouterr().out.splitlines()
    # a venv that cannot start a browser: no browser key either
    monkeypatch.setenv("SMOKE_ERR", "RuntimeError: Executable doesn't exist")
    assert sm.before(venv=_once_venv(tmp_path / "b", [], code=sm.UNAVAILABLE), **kw) == 0
    assert "browser" not in json.loads(out.read_text())
    assert (
        "before: browser half skipped: the smoke venv cannot start a browser (RuntimeError: Executable doesn't exist)"
        in capsys.readouterr().out.splitlines()
    )
    # a child cut short keeps the rows it printed; the rest are left out, and the HTTP reading is written as ever
    monkeypatch.setattr(sm, "BROWSER_SLACK", 0.0)  # cut at 5 × 0.5 s
    assert sm.before(venv=_once_venv(tmp_path / "c", rows[:2], sleep=30), **kw) == 0
    r = json.loads(out.read_text())
    assert r["browser"] == {"/": 1.23, "/inbox": None} and len(r["loads"]) == 5
    assert "before: the browser half was cut at 2.5 s" in capsys.readouterr().out.splitlines()


def test_browse_once_loads_each_page_once_cold_with_no_retry(monkeypatch, capsys):
    log = _playwright(monkeypatch, {"/inbox": "script", "/queue": "never", "/": "once", "/settings": "refused"})
    assert sm.browse("http://ui", bound=0.5, pause=0, once=True) == 0
    rows = _verdicts(capsys)
    assert list(rows) == [r for _, r in sm.PAGES]
    assert rows["/repo/shiftlead"]["error"] is None and isinstance(rows["/repo/shiftlead"]["load"], float)
    assert rows["/"]["load"] is None and rows["/"]["slow"]  # never retried: its one load did not fire
    assert rows["/queue"] == {
        "page": "Queue", "route": "/queue", "error": "load never fired within 0.5 s: Timeout 500ms exceeded.",
        "load": None, "slow": True,
    }  # fmt: skip
    assert rows["/inbox"]["error"] == "script error: TypeError: x is undefined" and rows["/inbox"]["load"] is None
    assert rows["/settings"]["error"].startswith("load failed:") and not rows["/settings"]["slow"]
    assert log == ["browser closed", "stopped"]
    got: dict = {}
    monkeypatch.setattr(sm, "browse", lambda *a, **kw: got.setdefault("a", a) and 0)
    sm.main(["--browser", "http://ui", "--bound", "20", "--once"])
    assert got["a"][-1] is True


def test_before_writes_the_reading_and_a_refused_port_leaves_its_pages_out(tmp_path, stub, capsys):
    port, b, _ = stub
    b["/queue"] = 0.8
    out = tmp_path / "r.json"
    ao = _ao(tmp_path, plan={"repo": ["hang"], "promote": ["fail"]})
    nv = tmp_path / "no-venv"
    assert (
        sm.before(unit=_unit(tmp_path, port), venv=nv, ao=ao, frm=FROM, sha=SHA, out=out, bound=0.5, ao_bound=ANSWER)
        == 0
    )
    r = json.loads(out.read_text())
    assert r["from"] == FROM and set(r) == {"from", "at", "loads", "ao"}
    assert r["loads"]["/queue"] is None and isinstance(r["loads"]["/"], float) and len(r["loads"]) == 5
    assert r["ao"]["ao repo --json"] is None and "ao promote status --json" not in r["ao"]  # failed another way: out
    assert isinstance(r["ao"]["ao status --json"], float)
    assert (tmp_path / "ao.log").read_text().splitlines() == [
        "status --json",
        "repo --json",
        "promote status --json",
        "service status --json",
    ]
    # a refused port: no reading of any page, so a slow page then fails
    dead = tmp_path / "dead"
    dead.mkdir()
    assert (
        sm.before(unit=_unit(dead, sm_free_port()), venv=nv, ao=_ao(dead), frm=FROM, sha=SHA, out=out, bound=0.5) == 0
    )
    assert json.loads(out.read_text())["loads"] == {}
    b["/queue"] = [0.8, 0.8]
    code, lines = _run(tmp_path, port, capsys, bound=0.5, frm=FROM, before_file=out)
    assert code == 1 and "no reading before the install" in lines[-1]


def test_before_reads_nothing_where_from_is_empty_or_the_commit_itself_and_always_exits_0(tmp_path, capsys):
    out = tmp_path / "r.json"
    for frm in (None, "", SHA):
        assert sm.before(unit=tmp_path / "u", ao="/nonexistent", frm=frm, sha=SHA, out=out) == 0
        assert not out.exists()
    unit = _unit(tmp_path, sm_free_port())  # never the live UI's port
    no = tmp_path / "no"
    assert sm.before(unit=unit, venv=no, ao="/nonexistent", frm=FROM, sha=SHA, out=no / "dir.json", bound=0.5) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith("no reading before the install:")


def test_the_run_takes_the_reading_before_the_install_and_git_ignores_it(monkeypatch, tmp_path):
    import yaml

    root = SCRIPT.parent.parent
    run = yaml.safe_load((root / ".shiftlead.yml").read_text())["promote"]["run"]
    first, _, rest = run.partition("; ")
    first, _, rest = rest.partition("; ")  # past `V=…`
    assert first == '"$V/python" scripts/smoke.py --before' and rest.startswith('"$V/pip" install')
    assert ".smoke-before.json" in (root / ".gitignore").read_text().splitlines()
    got: dict = {}
    monkeypatch.setattr(sm, "before", lambda **kw: got.update(kw) or 0)
    monkeypatch.setenv("SHIFTLEAD_PROMOTE_FROM", FROM)
    monkeypatch.setenv("SHIFTLEAD_PROMOTE_SHA", SHA)
    assert sm.main(["--before"]) == 0 and got == {"frm": FROM, "sha": SHA}


def _presses(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
    return path


def test_slow_presses_are_the_controls_whose_weeks_median_is_over_a_second(tmp_path):
    """§4.5 *Responsiveness* (TD-3191): the median, press to answer, of each control's presses in the last week."""
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    day = timedelta(days=1)

    def at(ago):
        return (now - ago).isoformat(timespec="seconds")

    f = _presses(tmp_path / "p.jsonl", [
        *({"at": at(day), "control": "board_decide", "answer_ms": ms} for ms in (900, 2400, 2600)),
        *({"at": at(day), "control": "kill", "answer_ms": ms} for ms in (100, 3000, 200)),
        {"at": at(8 * day), "control": "kill", "answer_ms": 9000},  # older than the week
        {"at": at(8 * day), "control": "ledger", "answer_ms": 9000},
        *({"at": at(2 * day), "control": "ledger_reply", "answer_ms": ms} for ms in (1200, 1500)),
        {"at": at(day), "control": "mode"},  # no figure: left out
    ])  # fmt: skip
    assert sm.slow_presses(f, now) == [
        "press board_decide over budget: median 2.4 s over 3 presses",
        "press ledger_reply over budget: median 1.4 s over 2 presses",
    ]
    assert sm.slow_presses(tmp_path / "absent.jsonl", now) == []


def test_a_control_made_slow_is_told_on_the_note_and_fails_nothing(tmp_path, stub, capsys):
    port, _, _ = stub
    now = datetime.now(UTC).isoformat(timespec="seconds")
    f = _presses(tmp_path / "p.jsonl", [
        {"at": now, "control": "kill", "answer_ms": 80},
        {"at": now, "control": "board_decide", "answer_ms": 1800},
    ])  # fmt: skip
    code, lines = _run(tmp_path, port, capsys, press_path=f)
    assert (
        code == 0
        and lines[-1] == f"smoke passed; press board_decide over budget: median 1.8 s over 1 press; {sm.SKIPPED}"
    )
    assert "press board_decide over budget: median 1.8 s over 1 press" in lines[:-1]
    assert sm.press_file().name == "press-timings.jsonl"


def _build(at: str, told: float | None, work: float = 236, read: float = 816, end: float = 178) -> dict:
    """A build's `rows` line as the UI's keeper writes it (TD-3581); `told_ms` only on one that met an event."""
    figures = {"build_ms": work + read, "read_ms": read, "work_ms": work, "keep_ms": end, "moved": 1}
    return {"at": at, "control": "rows", **figures, **({} if told is None else {"told_ms": told})}


def test_slow_rows_is_the_weeks_median_wait_to_be_drawn(tmp_path):
    """§4.5 *Responsiveness* (TD-3581): the UI's builds of the rows a page draws, a `rows` line each in the rows file,
    told when the last week's median `told_ms` is past two seconds, with those builds' reads, own work and end medians
    beside it; a line without `told_ms`, a press and an old build are not counted."""
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    at = (now - timedelta(hours=1)).isoformat(timespec="seconds")
    old = (now - timedelta(days=8)).isoformat(timespec="seconds")
    f = _presses(tmp_path / "p.jsonl", [
        *(_build(at, ms) for ms in (1700, 2400, 3600)),
        *(_build(at, None, work=9000) for _ in range(40)),  # the minute's builds, not judged
        *(_build(old, 10) for _ in range(9)),  # older than the week
        {"at": at, "control": "kill", "answer_ms": 50},  # a press, not a build
        {"at": at, "control": "rows"},  # no figure: left out
    ])  # fmt: skip
    assert sm.slow_rows(f, now) == [
        "rows over budget: median 2.4 s from a move told to its rows kept, over 3 builds"
        " (reads 816 ms, own work 236 ms, end 178 ms)"
    ]
    for told in (2000, 400):  # at two seconds, and under: silent
        assert sm.slow_rows(_presses(tmp_path / f"q{told}.jsonl", [_build(at, told)]), now) == []
    older = [_build(at, None), {"at": at, "control": "rows", "build_ms": 9000, "moved": 1}]
    assert sm.slow_rows(_presses(tmp_path / "o.jsonl", older), now) == [], "a line without told_ms is not judged"
    assert sm.slow_rows(tmp_path / "absent.jsonl", now) == []
    assert sm.slow_presses(f, now) == []  # a build is no press


def test_a_week_of_rows_builds_leaves_a_week_old_press_told(tmp_path):
    """The keeper builds every minute whatever moved, so its `rows` lines go to a file of their own: six days of a build
    a minute through `timing.keep_build` (8,640 lines, past the press file's 5,000) leave 20 presses six days old in the
    press file, still told, and the builds told from theirs (review of #6061, TD-3217)."""
    from shiftlead.ui import timing

    home = tmp_path / "home"
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    start = now - timedelta(days=6)
    for i in range(20):
        at = (start + timedelta(seconds=i)).isoformat(timespec="seconds")
        timing.keep_press(home, {"at": at, "control": "dismiss", "page": "/queue", "ok": True, "answer_ms": 3000.0})
    for m in range(6 * 24 * 60):
        at = (start + timedelta(minutes=m)).isoformat(timespec="seconds")
        timing.keep_build(home, _build(at, 2500.0))
    press = timing.press_file(home)
    assert sm.slow_presses(press, now) == ["press dismiss over budget: median 3.0 s over 20 presses"]
    assert sm.rows_file(press) == timing.rows_file(home)
    assert sm.slow_rows(sm.rows_file(press), now) == [
        "rows over budget: median 2.5 s from a move told to its rows kept, over 8640 builds"
        " (reads 816 ms, own work 236 ms, end 178 ms)"
    ]
    assert len(timing.rows_file(home).read_text().splitlines()) == 8640  # under its own 20,000: none cut


def test_the_rows_file_is_cut_back_to_its_own_last_lines(tmp_path, monkeypatch):
    """The rows file is cut as the press file is, at its own bound (`ROWS_KEPT`), counted afresh after a restart."""
    from shiftlead.ui import timing

    monkeypatch.setattr(timing, "ROWS_KEPT", 10)
    monkeypatch.setattr(timing, "FILE_SLACK", 5)
    f = timing.rows_file(tmp_path)
    f.write_text("".join(json.dumps({"control": "rows", "build_ms": i}) + "\n" for i in range(12)))
    for i in range(12, 16):
        timing.keep_build(tmp_path, {"control": "rows", "build_ms": i})
    got = [json.loads(x)["build_ms"] for x in f.read_text().splitlines()]
    assert got == list(range(6, 16))
    assert not timing.press_file(tmp_path).exists()


def test_a_rows_build_made_slow_is_told_on_the_note_and_fails_nothing(tmp_path, stub, capsys):
    """The UI's keeper writes each build's time to the home's rows file (`timing.keep_build`), and the smoke's note
    tells a slow one (TD-3217): a move held past a second here, by the keeper itself."""
    import asyncio

    from shiftlead.ui import rows, timing

    port, _, _ = stub
    home = tmp_path / "home"

    async def build():
        await asyncio.sleep(2.1)
        return {"board": ([], ""), "read_ms": 1.0, "repos_n": {"/r/a": 1}, "counts": {"n": {"/r/a": 2}}}

    async def run():
        keeper = rows.RowsKeeper(build, keep=lambda rec: timing.keep_build(home, rec))
        keeper._heard({"event": "repos", "root": "/r/a", "repo": {"n": 2}})
        assert await keeper.build_once()

    asyncio.run(run())
    f = timing.press_file(home)
    code, lines = _run(tmp_path, port, capsys, press_path=f)
    told = [t for t in lines[-1].split("; ") if t.startswith("rows over budget: median ")]
    assert code == 0 and len(told) == 1 and " from a move told to its rows kept, over 1 build (reads " in told[0]


# TD-4315 (design §6 *A home that has just started is given three minutes to settle*): no answer inside `SETTLE` of the
# UI's port answering is tried again and spends no retry. Each runs on the smoke's own bounds and a clock it moves.

SETTLING = {"settle": sm.SETTLE, "pause": sm.RETRY_PAUSE}


def _loads(monkeypatch, clock, plan: dict, takes: dict | None = None) -> list[str]:
    """`timed_fetch` faked on the clock: `plan[route]` is how many of its loads get no answer (True: every one), each
    taking its bound; another takes `takes[route]` seconds, 1 by default. Returns each route asked."""
    seen: list[str] = []

    def timed_fetch(base, page, route, bound):
        seen.append(route)
        left = plan.get(route, 0)
        slow = left is True or left > 0
        if slow and left is not True:
            plan[route] = left - 1
        total = bound if slow else (takes or {}).get(route, 1.0)
        clock.now += total
        why = f"{page} {route}: no answer within {bound:g} s" if slow else None
        got = {"page": page, "route": route, "status": None if slow else 200, "first": None if slow else 0.01}
        return got | {"total": total, "bytes": 0, "decoded": 0, "timing": "", "why": why, "slow": slow}

    monkeypatch.setattr(sm, "timed_fetch", timed_fetch)
    return seen


def test_a_page_unanswered_twice_while_the_home_starts_passes_and_says_how_long_after_the_ui(
    tmp_path, stub, clock, monkeypatch, capsys
):
    port, _, _ = stub
    seen = _loads(monkeypatch, clock, {"/queue": 2})
    code, lines = _run(tmp_path, port, capsys, **SETTLING)
    assert code == 0, lines[-1]
    assert "Queue /queue slow while the home started: answered in 1.0 s, 75 s after the UI" in lines[-1].split("; ")
    assert seen.count("/queue") == 4 and clock.slept == [15.0, 15.0] and "slow once" not in lines[-1]


def test_a_page_never_answered_is_judged_after_the_three_minutes_with_its_one_retry(
    tmp_path, stub, clock, monkeypatch, capsys
):
    port, _, _ = stub
    for was, want in ((12.0, 1), (None, 0)):
        clock.now, clock.slept = 0.0, []
        seen = _loads(monkeypatch, clock, {"/queue": True})
        _before(tmp_path, loads={"/queue": was})
        code, lines = _run(tmp_path, port, capsys, frm=FROM, **SETTLING)
        assert code == want, lines[-1]
        assert sm.SETTLE < clock.now < sm.DEADLINE
        assert sum("(its retry)" in ln for ln in lines) == 1
        if want:
            assert lines[-1].startswith("smoke failed: Queue /queue: no answer within 20 s, twice; 12.0 s before")
            assert seen.count("/queue") == 7  # from 4 s, a try each 35 s while one begins by 180, then the retry
        else:
            assert f"Queue /queue slow, as before the install (no answer within 20 s) — {LOAD}" in lines[-1]


def _reads(monkeypatch, clock, cmd: str, kind: str, times: int | bool) -> list[str]:
    """`ao_once` faked on the clock: `cmd`'s first `times` calls (True: every one) are `slow` or `down`."""
    calls: list[str] = []
    left = [times]

    def ao_once(ao, args, bound):
        name = " ".join(args[:-1])
        calls.append(name)
        if name == cmd and (left[0] is True or left[0] > 0):
            left[0] = left[0] if left[0] is True else left[0] - 1
            secs = bound if kind == "slow" else 1.0
            clock.now += secs
            why = f"ao {cmd} --json: no answer within {bound:g} s" if kind == "slow" else f"ao {cmd} --json exited 3: x"
            return kind, why, secs
        clock.now += 1.0
        return "ok", {}, 1.0

    monkeypatch.setattr(sm, "ao_once", ao_once)
    return calls


@pytest.mark.parametrize("kind", ["slow", "down"])
def test_an_ao_read_with_no_answer_while_the_home_starts_is_as_a_page(tmp_path, stub, clock, monkeypatch, capsys, kind):
    port, _, _ = stub
    _loads(monkeypatch, clock, {})
    calls = _reads(monkeypatch, clock, "repo", kind, 2)
    code, lines = _run(tmp_path, port, capsys, **SETTLING)
    assert code == 0, lines[-1]
    assert calls.count("repo") == 3
    assert any(
        t.startswith("ao repo --json slow while the home started: answered in 1.0 s, ") for t in lines[-1].split("; ")
    )
    for was, told in ((0.4, False), (None, kind == "slow")):  # an exit 3 is never told
        clock.now = 0.0
        calls = _reads(monkeypatch, clock, "repo", kind, True)
        _before(tmp_path, ao={"ao repo --json": was})
        code, lines = _run(tmp_path, port, capsys, frm=FROM, **SETTLING)
        assert sm.SETTLE < clock.now < sm.DEADLINE
        assert sum("ao repo --json" in ln for ln in lines[:-1] if not ln.startswith("told")) == calls.count("repo")
        if told:
            assert code == 0 and "ao repo --json slow, as before the install" in lines[-1]
        else:
            assert code == 1 and lines[-1].startswith("smoke failed: ao repo --json"), lines[-1]
            assert "twice" in lines[-1]


def test_the_build_read_with_a_null_build_is_tried_again_while_the_home_starts(tmp_path, stub, clock, capsys):
    port, _, _ = stub
    ao = _ao(tmp_path, plan={"service": ["null"] * 3 + [f"build:{SHA}"]})
    code, lines = _run(tmp_path, port, capsys, sha=SHA, ao=ao, **SETTLING)
    assert code == 0, lines[-1]
    told = "ao service status --json slow while the home started: answered in 0.0 s, 45 s after the UI"
    assert told in lines[-1].split("; ")
    (tmp_path / "ao.log").unlink()
    clock.now = 0.0
    code, lines = _run(tmp_path, port, capsys, sha=SHA, ao=_ao(tmp_path, plan={"service": ["null"] * 99}), **SETTLING)
    assert code == 1 and lines[-1] == "smoke failed: running build unknown"
    # a try every 15 s from the port to 180 s, then the one retry
    assert len((tmp_path / "ao.log").read_text().splitlines()) == 14
    (tmp_path / "ao.log").unlink()
    code, lines = _run(
        tmp_path, port, capsys, sha=SHA, ao=_ao(tmp_path, plan={"service": ["nocommit"] * 99}), **SETTLING
    )
    assert code == 1 and lines[-1] == "smoke failed: running build unknown"
    assert len((tmp_path / "ao.log").read_text().splitlines()) == 2  # an answer: the one retry it has


@pytest.mark.parametrize(
    ("page", "ao", "why"),
    [
        (500, None, "Queue /queue: status 500"),
        ("cut", None, "Queue /queue: the body does not end its </html>"),
        ("short", None, "Queue /queue: IncompleteRead"),
        (None, {"repo": ["fail"]}, "ao repo --json exited 2: boom: repo"),
        (None, {"repo": ["prose"]}, "ao repo --json: its output is not JSON"),
        (None, {"service": [f"build:{FROM}"]}, "running build fffffff is not the promoted aaaaaaa"),
    ],
)
def test_what_fails_at_once_still_does_while_the_home_starts(tmp_path, stub, clock, capsys, page, ao, why):
    port, b, _ = stub
    b["/queue"] = page
    plan = {"service": [f"build:{SHA}"]} | (ao or {})
    code, lines = _run(tmp_path, port, capsys, sha=SHA, ao=_ao(tmp_path, plan=plan), **SETTLING)
    assert code == 1 and lines[-1].startswith(f"smoke failed: {why}"), lines[-1]
    assert clock.slept == []


def test_a_refused_connection_fails_at_once_while_the_home_starts(tmp_path, clock, monkeypatch, capsys):
    monkeypatch.setattr(sm, "wait_for", lambda *a: None)  # the port answered, then refuses
    code, lines = _run(tmp_path, sm_free_port(), capsys, **SETTLING)
    assert code == 1 and lines[-1].startswith("smoke failed: Sessions /: ") and "refused" in lines[-1]
    assert clock.slept == []


def test_a_slow_load_after_the_three_minutes_has_the_one_retry_and_the_reading_before_loads_once(
    tmp_path, stub, clock, monkeypatch, capsys
):
    port, _, _ = stub
    seen = _loads(monkeypatch, clock, {"/queue": True}, takes={"/": 100.0})
    _before(tmp_path, loads={"/queue": 3.0})
    code, lines = _run(tmp_path, port, capsys, frm=FROM, **SETTLING)
    assert code == 1 and lines[-1].startswith("smoke failed: Queue /queue: no answer within 20 s, twice; 3.0 s before")
    assert seen.count("/queue") == 2 and clock.slept == [15.0]
    seen.clear()
    kw = {"unit": _unit(tmp_path, port), "venv": tmp_path / "no-venv", "ao": _ao(tmp_path), "frm": FROM, "sha": SHA}
    assert sm.before(out=tmp_path / "r.json", **kw) == 0
    assert seen == [r for _, r in sm.PAGES]


def _half(monkeypatch, clock, tmp_path, behave: dict[str, str]) -> Path:
    """The browser half run for real, in this process: the smoke venv's `python` is `main` on a faked Playwright
    whose timeouts move the clock."""
    _playwright(monkeypatch, behave)
    monkeypatch.setattr(_Page, "clock", clock)
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "bin" / "python").touch()
    real = subprocess.run

    def run(argv, *a, **kw):
        if argv[0] != str(venv / "bin" / "python"):
            return real(argv, *a, **kw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sm.main(argv[2:])
        return types.SimpleNamespace(stdout=out.getvalue(), stderr="", returncode=code)

    monkeypatch.setattr(sm.subprocess, "run", run)
    return venv


def test_a_load_that_fires_on_its_third_try_while_the_home_starts_passes(tmp_path, stub, clock, monkeypatch, capsys):
    port, _, _ = stub
    venv = _half(monkeypatch, clock, tmp_path, {"/queue": "twice"})
    code, lines = _run(tmp_path, port, capsys, venv=venv, **SETTLING)
    assert code == 0, lines[-1]
    assert "Queue /queue slow while the home started: answered in 0.0 s, 70 s after the UI" in lines[-1].split("; ")


def test_a_page_late_on_a_free_try_and_again_on_its_retry_is_told_for_both(tmp_path, stub, monkeypatch, capsys):
    port, _, _ = stub
    row = {"page": "Queue", "route": "/queue", "error": None, "dom": [], "slow": False, "retry": 1.0}
    venv = _venv(tmp_path, [row | {"settled": [15.0, 54.0]}])
    code, lines = _run(tmp_path, port, capsys, venv=venv, **SETTLING)
    assert code == 0, lines[-1]
    said = lines[-1].split("; ")
    assert "Queue /queue slow once: its load fired in 1.0 s on its retry" in said
    assert any(t.startswith("Queue /queue slow while the home started: answered in 15.0 s") for t in said), said


def test_a_load_that_never_fires_is_judged_after_the_three_minutes(tmp_path, stub, clock, monkeypatch, capsys):
    port, _, _ = stub
    venv = _half(monkeypatch, clock, tmp_path, {"/queue": "never"})
    for was, want in ((14.0, 1), (None, 0)):
        clock.now, clock.slept = 0.0, []
        f = _before(tmp_path)
        f.write_text(json.dumps(json.loads(f.read_text()) | {"browser": {"/queue": was}}))
        code, lines = _run(tmp_path, port, capsys, venv=venv, frm=FROM, **SETTLING)
        assert code == want, lines[-1]
        assert sm.SETTLE < clock.now < sm.DEADLINE
        if want:
            assert "its load did not fire within 20 s, twice; 14.0 s before the install" in lines[-1]
        else:
            assert "Queue /queue slow, as before the install (its load did not fire" in lines[-1]


def test_a_script_error_fails_at_once_in_a_load_that_never_fires_while_the_home_starts(
    tmp_path, stub, clock, monkeypatch, capsys
):
    port, _, _ = stub
    venv = _half(monkeypatch, clock, tmp_path, {"/queue": "script-never"})
    code, lines = _run(tmp_path, port, capsys, venv=venv, **SETTLING)
    assert code == 1 and lines[-1] == "smoke failed: Queue /queue: script error: TypeError: x is undefined"
    assert clock.slept == []


def test_a_browser_half_that_starts_after_the_three_minutes_has_the_one_retry(
    tmp_path, stub, clock, monkeypatch, capsys
):
    port, _, _ = stub
    _loads(monkeypatch, clock, {}, takes={"/": 100.0})
    venv = _half(monkeypatch, clock, tmp_path, {"/queue": "never"})
    code, lines = _run(tmp_path, port, capsys, venv=venv, **SETTLING)
    assert code == 1 and "its load did not fire within 20 s, twice" in lines[-1]
    assert clock.slept == [15.0]


def test_a_page_that_hangs_in_the_browser_alone_is_judged_inside_the_deadline_after_the_ports_whole_wait(
    tmp_path, stub, clock, monkeypatch, capsys
):
    port, _, _ = stub

    def wait_for(*a):
        clock.now += sm.WAIT_BOUND

    monkeypatch.setattr(sm, "wait_for", wait_for)
    venv = _half(monkeypatch, clock, tmp_path, {"/queue": "never"})
    code, lines = _run(tmp_path, port, capsys, venv=venv, **SETTLING)
    assert code == 1 and lines[-1].startswith("smoke failed: Queue /queue: its load did not fire"), lines[-1]
    assert clock.now <= sm.WAIT_BOUND + 235 < sm.DEADLINE


def test_the_browser_halfs_timeout_grows_by_what_is_left_of_the_three_minutes(tmp_path, monkeypatch):
    got = []

    def run(argv, *a, **kw):
        got.append((argv, kw["timeout"]))
        return types.SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr(sm.subprocess, "run", run)
    sm.browser(tmp_path / "python", "http://ui", settle=100.0)
    argv, timeout = got[0]
    assert timeout == sm.browser_timeout() + 100 and argv[argv.index("--settle") + 1] == "100"
