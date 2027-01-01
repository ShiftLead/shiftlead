#!/usr/bin/env python3
"""This repo's smoke (design §6 *The smoke*, *This repo's smoke*; TD-812): once a promote's `check` reads
the new commit live, load five pages (`PAGES`: Sessions, Inbox, Queue, one Repo page, Settings) and read `ao`
against the live copy, so a build that breaks on the person's real state is put back within minutes.
`.shiftlead.yml`'s `smoke:` runs it in the tree, under the live venv's interpreter.

It presses nothing and changes nothing: GETs and reads only. It loads no Focus — opening one is the
person's *seen* (§4.2) and its attach sizes the pane (§4.6) — and never runs `ao inbox`, which marks
entries read (§4.10). Its browser's pages read as hidden to their own scripts (`UNSEEN`), so none tells the home that
the person is looking, which would leave what falls due untold for two minutes (§4.10 *Looking*; TD-3183).

- It waits up to `WAIT_BOUND` for the UI's plain port, read from the installed unit's `ExecStart`
  (`--bind`, `--port`): loopback when `--bind` is absent or `0.0.0.0`, `DEFAULT_PORT` when the unit is
  absent or names no port.
- Where `SHIFTLEAD_PROMOTE_SHA` is set, `ao service status --json` is read first and its
  `build.built_from.commit` must be that full commit (TD-1041): a run that installed and then failed its restart
  leaves the old units serving. Skipped, with a line, when it is unset.
- A page fails at once on a status other than 200, a body that does not end its `</html>`, a gzipped body that
  does not read, a connection refused once the port answered, and in the browser half an uncaught script error.
- A slow load (past `PAGE_BOUND`, a body still coming at it, a browser `load` that never fires) is retried once a
  page after `RETRY_PAUSE`; slow again, it is judged against the reading before the install (`--before`, TD-2513):
  told where that got no answer within the bound either, else failed. A browser `load` is judged like against like
  (TD-3096): against the reading's browser load of the route where it has one, else its HTTP load. An `ao` read past
  `AO_BOUND` or exiting 3 is retried and judged the same way.
- For `SETTLE` from the UI's port answering the home has only just started (TD-4315): a load or read that got no
  answer (a load or an `ao` read past its bound, a `load` that never fires, an `ao` read's exit 3, the running
  build's read with a null `build`) is tried again after `RETRY_PAUSE` and spends no retry, where that try begins
  inside it. One that answers then is told, with how long after the UI's port answered it did.
- Before it fails for anything or tells anything slow it reads the units (`UNITS`): one stopped by hand makes it
  exit `NO_VERDICT` (75: it cannot judge the build); one not loaded, failed, restarting or killed out of memory
  fails, named. Every slow or unanswered line ends with the host's load.
- `DEADLINE` from its start, no load, read or retry starts whose bound would end past it; what that leaves
  unreached is never passed: exit 75.
- Where `settings.yml` has `reach:`, the Sessions page and the Queue load once more through `reach.url`: told in the
  log, failing nothing.
- `ao status --json`, `ao repo --json`, `ao promote status --json` and `ao service status --json` must each exit 0
  with JSON.
- Each page is loaded twice, the first printed *cold* and the second judged against §4.5 *Page loads*'
  budget (`BUDGET`, `WIRE_BUDGET`, `DOM_BUDGET`, TD-805, and its size decoded, `DECODED_BUDGET`: 850 KB on the
  Queue, 1 MB on any other page, TD-4345): a page over it is told on the last line, naming
  the page and its longest `Server-Timing` step, and fails nothing (TD-881).
- It reads the home's press timings (`press-timings.jsonl`, the person's own presses, TD-3191): a control whose
  presses over the last week have a median, press to answer, over `PRESS_BUDGET` is told on the last line, one line
  a control, and fails nothing. It presses nothing itself.
- Beside it the home's rows timings (`rows-timings.jsonl`, the UI's builds of the rows a page draws, a `rows` line
  each, §4.4 *The rows a page draws*, TD-3217): the last week's median of what a move waited to be drawn (`told_ms`,
  TD-3581) is told after the presses when past `ROWS_BUDGET`, with those builds' reads, own work and end, and fails
  nothing.
- After a page's second load the browser half reads the document's width at each of `WIDTHS` (§4.5 *Widths*, TD-3170),
  with no load of its own, once the page is laid out whole: one wider than its window, or one never laid out whole, is
  told on the last line, one line a page, and fails nothing.
- Last of all the browser half reads the main thread's long tasks on the Queue and its needs-you view
  (`smoke_tasks.py`, §4.5 *Responsiveness* rule 4, TD-4496), three reads each over the five seconds after the first
  paint: a line a page in the log, and on the last line one for a page over 300 ms of processor time at a load the rule
  judges at. It fails nothing, a child cut or exiting nonzero in these reads among it.

One log line per load (page, route, status, first byte, total, bytes on the wire, the browser half's DOM
ready, the page's `Server-Timing` steps). Exit 0 when all pass, with *smoke passed* then each thing told,
`; `-separated, as the last line; 1 with *smoke failed: <the first failure>*; 75 with *smoke could not judge: …*.

`--before`, the first step of `.shiftlead.yml`'s `run:`, reads each page and each `ao` read once against the copy
still live, then, where the smoke venv exists, its browser half (`--browser --once`: each page loaded once, cold, no
retry), and writes `.smoke-before.json` in its cwd (`{from, at, loads, ao, browser}`: seconds, or null for no answer
or no `load` within the bound, a key left out for a failure another way or a script error; no `browser` key where the
browser half was skipped); it always exits 0.

The browser half needs Playwright and its Chromium headless shell, in a venv of their own that
`scripts/smoke.py --setup` makes once, at a person's hand, in `SMOKE_VENV` — never inside the live venv.
The script re-runs itself under that venv's python for the browser half (`--browser`); without it, the
HTTP half alone judges.

    "$HOME/.local/share/shiftlead-venv/bin/python" scripts/smoke.py
    "$HOME/.local/share/shiftlead-venv/bin/python" scripts/smoke.py --before
    "$HOME/.local/share/shiftlead-venv/bin/python" scripts/smoke.py --setup
    "$HOME/.local/share/shiftlead-venv/bin/python" scripts/smoke.py --tasks

`--tasks` reads the installed UI's two Queue pages (or those of an address given after it) the same way by hand,
`--reads` reads of each over `--window` seconds, prints each read and the medians, and exits; `--page /` (repeatable)
reads the pages named in their place. The page stays seen, so a re-read draws as a person's does, and every request
but a GET is answered in the page (`smoke_tasks.SILENT`).
"""

from __future__ import annotations

import argparse
import gzip
import http.client
import json
import os
import re
import shlex
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the script's own directory, where a test loads it by path
import smoke_tasks  # noqa: E402

PAGES = (
    ("Sessions", "/"),
    ("Inbox", "/inbox"),
    ("Queue", "/queue"),
    ("Repo", "/repo/shiftlead"),
    ("Settings", "/settings"),
)
REACH_PAGES = (("Sessions", "/"), ("Queue", "/queue"))  # the route the person uses: told, failing nothing
SERVICE_READ = ("service", "status", "--json")  # the running build (TD-1041)
AO_READS = (("status", "--json"), ("repo", "--json"), ("promote", "status", "--json"), SERVICE_READ)  # never `ao inbox`
PAGE_BOUND = 20.0  # seconds a load may take: the smoke's own, not a page budget (those are TD-805's)
WAIT_BOUND = 90.0  # seconds for the UI's port to answer: the run restarts the UI after the agent
AO_BOUND = 60.0
RETRY_PAUSE = 15.0  # before a slow load's or read's one retry (TD-2513)
SETTLE = 180.0  # from the UI's port answering: a home this new has no answer tried again for free (TD-4315)
DEADLINE = 480.0  # from the smoke's start, two minutes under the home's SMOKE_BOUND: nothing starts past it
UNITS_BOUND = 10.0  # each `systemctl` call, DEADLINE or not
BROWSER_SLACK = 60.0  # the browser half's timeout past every load it may make at its bound
NO_VERDICT = 75  # sysexits' temporary failure: the smoke cannot judge the build (promote.SMOKE_NO_VERDICT)
BEFORE_FILE = ".smoke-before.json"  # the reading before the install, in the run's tree (git-ignored)
UNITS = (("shiftlead-agent.service", "the host agent"), ("shiftlead-ui.service", "the UI"))
SMOKE_VENV = Path("~/.local/share/shiftlead-smoke").expanduser()
UNIT = Path("~/.config/systemd/user/shiftlead-ui.service").expanduser()  # service.UNIT_DIR's
DEFAULT_PORT = 8765  # service.DEFAULT_PORT
SKIPPED = "browser half skipped: run scripts/smoke.py --setup"
UNAVAILABLE = 3  # `--browser`'s exit when Playwright or Chromium cannot start: the venv's fault, not the build's
DOWN = 3  # `ao`'s exit when the host agent does not answer (§4.7)
# §4.5 *Page loads*' budget for a page's second load (TD-805), told and never failed: first byte by route,
# the HTML on the wire, and DOM ready, in seconds and bytes
BUDGET = {"/": 0.5, "/inbox": 0.5, "/queue": 0.5, "/repo/shiftlead": 0.5, "/settings": 0.2}
WIRE_BUDGET = 150 * 1024
# the HTML decoded, by route, as `(bytes, as told)` (TD-4345): a page that grows with the home holds on the wire long
# after it has grown past this
DECODED_BUDGET = {"/queue": (850 * 1024, "850 KB")}
DECODED_DEFAULT = (1024 * 1024, "1 MB")
PRESS_BUDGET = 1.0  # §4.5 *Responsiveness*: a press's answer, in seconds, its median over the week told (TD-3191)
PRESS_WEEK = 7 * 86400.0
ROWS_BUDGET = 2000.0  # §4.5 *Responsiveness*: what a move waits to be drawn, ms, the week's median (TD-3581)
DOM_BUDGET = 1.0
DOM_READY = "() => (performance.getEntriesByType('navigation')[0] || {}).domContentLoadedEventEnd ?? null"
# §4.5 *Widths* (TD-3170): each shape at a common width and at its narrowest, in px, and the height they are read at
WIDTHS = (1440, 1101, 820, 721, 390, 360)
WIDTHS_HIGH = 900
DOC_WIDTH = "() => document.documentElement.scrollWidth"
# the Queue skips what is out of the window until its idle steps have run (§4.5 *Responsiveness* rule 4, TD-4495), and a
# skipped card's overflow is clipped and its text is empty: a page is read once the root's mark is gone
WHOLE = "() => document.documentElement.dataset.soon === undefined"
# Run in a page before its own scripts: its document reads as hidden, so it says so on its event stream and its count
# read leaves `watching` out (§4.10 *Looking*, TD-3183). Never Playwright's routing of requests, which turns the
# browser's cache off, and the second load is judged with it
UNSEEN = """for (const [k, v] of [['visibilityState', 'hidden'], ['hidden', true]])
  Object.defineProperty(Document.prototype, k, { configurable: true, get: () => v });"""
MISSING = object()  # no reading before the install of a route or read


def browser_timeout(bound: float = PAGE_BOUND, pause: float = RETRY_PAUSE) -> float:
    """The browser half's uncut timeout: every load it may make at its bound — a page's two loads and its one
    retry with the pause before it, five pages, then the Queue's task reads (`smoke_tasks.reads_bound`) — and
    `BROWSER_SLACK` (845 s at the smoke's own bounds)."""
    return len(PAGES) * (2 * bound + pause + bound) + smoke_tasks.reads_bound(bound) + BROWSER_SLACK


class Failed(Exception):
    """The first failure: the smoke's last line."""


class NoVerdict(Exception):
    """The smoke cannot judge the build: its last line, exit `NO_VERDICT`."""


def address(unit: Path = UNIT) -> tuple[str, int]:
    """The UI's plain address from the installed unit's `ExecStart`: `--bind` (loopback when absent or
    `0.0.0.0`) and `--port` (`DEFAULT_PORT` when the unit is absent or names none)."""
    try:
        text = unit.read_text(encoding="utf-8")
    except OSError:
        text = ""
    line = next((ln.split("=", 1)[1] for ln in text.splitlines() if ln.startswith("ExecStart=")), "")
    try:
        argv = shlex.split(line)
    except ValueError:
        argv = line.split()

    def opt(name: str) -> str | None:
        for i, a in enumerate(argv):
            if a == name and i + 1 < len(argv):
                return argv[i + 1]
            if a.startswith(name + "="):
                return a.split("=", 1)[1]
        return None

    bind = opt("--bind")
    host = "127.0.0.1" if bind in (None, "", "0.0.0.0", "::") else bind
    port = opt("--port")
    return host, int(port) if port and port.isdigit() else DEFAULT_PORT


def base_of(host: str, port: int) -> str:
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def wait_for(host: str, port: int, bound: float = WAIT_BOUND) -> str | None:
    """Until the port takes a connection, up to `bound` seconds: None, or why it did not."""
    end = time.monotonic() + bound
    while True:
        try:
            with socket.create_connection((host, port), timeout=2):
                return None
        except OSError as e:
            if time.monotonic() >= end:
                return f"the UI did not answer on {host}:{port} within {bound:g} s: {e}"
            time.sleep(1)


def load(base: str, page: str, route: str, bound: float = PAGE_BOUND) -> tuple[str, str | None]:
    """One GET, cut at its bound: `(the log line, why it failed or None)`."""
    got = timed_fetch(base, page, route, bound)
    return line_of(got), got["why"]


def fetch(base: str, page: str, route: str, bound: float = PAGE_BOUND) -> dict[str, Any]:
    """One GET taking gzip, as a browser does: its page, route, status, first byte and total (seconds), its
    bytes on the wire and decoded, its `Server-Timing`, why it failed (None when it did not) and whether it was slow — no
    answer within `bound`, or a body still coming at it."""
    t0 = time.monotonic()
    first, body, status, why, timing, zipped, slow = None, b"", None, None, "", False, False
    req = urllib.request.Request(base + route, headers={"Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=bound) as r:
            first, status, timing = time.monotonic() - t0, r.status, r.headers.get("Server-Timing") or ""
            body = r.read()
            zipped = (r.headers.get("Content-Encoding") or "").lower() == "gzip"
    except urllib.error.HTTPError as e:
        first, status, timing = time.monotonic() - t0, e.code, e.headers.get("Server-Timing") or ""
        body = e.read() or b""
    except (OSError, ValueError, http.client.HTTPException) as e:  # a body cut short is an IncompleteRead
        reason = getattr(e, "reason", None) or e
        if isinstance(reason, TimeoutError):  # the socket's own bound, which is the page's
            why, slow = f"{page} {route}: no answer within {bound:g} s", True
        else:
            why = f"{page} {route}: {reason}"
    total, wire = time.monotonic() - t0, len(body)
    if why is None and total > bound:  # a body still coming at the bound
        why, slow = f"{page} {route}: no answer within {bound:g} s", True
    if why is None and zipped:
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError, zlib.error) as e:
            why = f"{page} {route}: its gzipped body does not read: {e}"
    if why is None and status != 200:
        why = f"{page} {route}: status {status}"
    elif why is None and not body.rstrip().lower().endswith(b"</html>"):
        why = f"{page} {route}: the body does not end its </html> ({len(body)} bytes)"
    got = {
        "page": page,
        "route": route,
        "status": status,
        "first": first,
        "total": total,
        "bytes": wire,
        "decoded": len(body),
    }
    return got | {"timing": timing, "why": why, "slow": slow}


def timed_fetch(base: str, page: str, route: str, bound: float = PAGE_BOUND) -> dict[str, Any]:
    """`fetch`, cut at `bound` by the clock: a load still running then got no answer within it, whatever the
    socket's own timeout would have let it run on (a body trickling in)."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["got"] = fetch(base, page, route, bound)
        except Exception as e:  # never a hung smoke for a reader's fault
            box["error"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(bound)
    if "got" in box:
        return box["got"]
    if "error" in box:
        e = box["error"]
        return {
            "page": page,
            "route": route,
            "status": None,
            "first": None,
            "total": 0.0,
            "bytes": 0,
            "decoded": 0,
            "timing": "",
        } | {
            "why": f"{page} {route}: {e}",
            "slow": False,
        }
    why = f"{page} {route}: no answer within {bound:g} s"
    return {
        "page": page,
        "route": route,
        "status": None,
        "first": None,
        "total": bound,
        "bytes": 0,
        "decoded": 0,
        "timing": "",
    } | {
        "why": why,
        "slow": True,
    }


def steps_of(header: str) -> list[tuple[str, float]]:
    """A `Server-Timing` value's steps, `(name, ms)`, in its order; one with no `dur` is left out."""
    out = []
    for part in header.split(","):
        name, _, params = part.strip().partition(";")
        dur = re.search(r"(?:^|;)\s*dur=([0-9.]+)", params)
        if name and dur:
            out.append((name.strip(), float(dur.group(1))))
    return out


def line_of(got: dict[str, Any], dom: float | None = None, cold: bool = False) -> str:
    """One load's log line: the HTTP half's numbers, the browser half's DOM ready (seconds) when it ran,
    and the page's `Server-Timing` steps."""
    first = f"{got['first']:.2f} s" if got["first"] is not None else "-"
    line = f"{got['page']} {got['route']}{' · cold' if cold else ''} · {got['status'] or '-'} · first byte {first}"
    line += f" · total {got['total']:.2f} s · {got['bytes']} bytes"
    if dom is not None:
        line += f" · DOM ready {dom:.2f} s"
    steps = steps_of(got["timing"])
    return line + (" · " + ", ".join(f"{n} {ms:.0f} ms" for n, ms in steps) if steps else "")


def over_budget(got: dict[str, Any], dom: float | None = None) -> str | None:
    """What a judged load is over §4.5 *Page loads*' budget by, with its longest `Server-Timing` step —
    the line told on the promote's note — or None when it is under."""
    over = []
    fb = BUDGET.get(got["route"])
    if fb is not None and got["first"] is not None and got["first"] > fb:
        over.append(f"first byte {got['first']:.2f} s over {fb:g} s")
    if got["bytes"] > WIRE_BUDGET:
        over.append(f"{got['bytes'] // 1024} KB of HTML over {WIRE_BUDGET // 1024} KB")
    most, named = DECODED_BUDGET.get(got["route"], DECODED_DEFAULT)
    if got["decoded"] > most:
        over.append(f"{got['decoded'] // 1024} KB of HTML decoded over {named}")
    if dom is not None and dom > DOM_BUDGET:
        over.append(f"DOM ready {dom:.2f} s over {DOM_BUDGET:g} s")
    if not over:
        return None
    steps = [s for s in steps_of(got["timing"]) if s[0] != "total"]
    longest = max(steps, key=lambda s: s[1], default=None)
    return f"{got['page']} over budget: {', '.join(over)}" + (
        f" — longest step {longest[0]} {longest[1]:.0f} ms" if longest else ""
    )


def press_file() -> Path:
    """The home's press timings (`shiftlead.ui.timing.FILE`, TD-3191): `$SHIFTLEAD_HOME`'s, else `~/.shiftlead`'s."""
    return Path(os.environ.get("SHIFTLEAD_HOME") or "~/.shiftlead").expanduser() / "press-timings.jsonl"


def rows_file(press: Path) -> Path:
    """The home's rows timings (`shiftlead.ui.timing.ROWS_FILE`, TD-3217), beside its press timings."""
    return press.with_name("rows-timings.jsonl")


def slow_presses(path: Path, now: datetime | None = None) -> list[str]:
    """§4.5 *Responsiveness* (TD-3191): each control whose presses in the press file over the last `PRESS_WEEK`
    have a median, press to answer, over `PRESS_BUDGET` — a line each for the promote's note, slowest first. A file
    that is absent or unreadable, or a line that does not read, tells nothing: the figures fail nothing."""
    now = now or datetime.now(UTC)
    by: dict[str, list[float]] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    for line in lines:
        try:
            rec = json.loads(line)
            at = datetime.fromisoformat(rec["at"])
            ms = float(rec["answer_ms"])
            control = str(rec["control"])
        except (ValueError, KeyError, TypeError):
            continue
        if at.tzinfo is not None and (now - at).total_seconds() <= PRESS_WEEK:
            by.setdefault(control, []).append(ms)
    medians = {c: statistics.median(v) for c, v in by.items()}
    slow = sorted((c for c, m in medians.items() if m > PRESS_BUDGET * 1000), key=lambda c: -medians[c])
    told = []
    for c in slow:
        n = len(by[c])
        told.append(f"press {c} over budget: median {medians[c] / 1000:.1f} s over {n} press{'' if n == 1 else 'es'}")
    return told


def slow_rows(path: Path, now: datetime | None = None) -> list[str]:
    """§4.5 *Responsiveness* (TD-3217, TD-3581): the UI's builds of the rows a page draws, each a `rows` line of the
    rows file. Judged is the median `told_ms`, what a move waited to be drawn, over the last `PRESS_WEEK`'s builds that
    met an event: past `ROWS_BUDGET` it is told, with those builds' reads, own work and end medians beside it — one
    line, or none. A line without `told_ms`, a build only the minute or a session's delta asked for, is not judged. A
    file that is absent or unreadable, or a line that does not read, tells nothing."""
    now = now or datetime.now(UTC)
    took: list[tuple[float, float, float, float]] = []  # each build's wait, reads, own work and end
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    for line in lines:
        try:
            rec = json.loads(line)
            if rec.get("control") != "rows":
                continue
            at = datetime.fromisoformat(rec["at"])
            ms = (float(rec["told_ms"]), float(rec["read_ms"]), float(rec["work_ms"]), float(rec["keep_ms"]))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if at.tzinfo is not None and (now - at).total_seconds() <= PRESS_WEEK:
            took.append(ms)
    if not took:
        return []
    told, reads, work, end = (statistics.median(xs) for xs in zip(*took, strict=True))
    if told <= ROWS_BUDGET:
        return []
    builds = f"{len(took)} build{'' if len(took) == 1 else 's'}"
    over = f"median {told / 1000:.1f} s from a move told to its rows kept, over {builds}"
    return [f"rows over budget: {over} (reads {reads:.0f} ms, own work {work:.0f} ms, end {end:.0f} ms)"]


def too_wide(row: dict[str, Any]) -> str | None:
    """What the browser half's `widths` (`{window px: document px}`) says of a page wider than its window, each width it
    is so at (§4.5 *Widths*), or None."""
    got = row.get("widths")
    if "widths" in row and got is None:
        return f"{row.get('page')} {row.get('route')} widths not read: the page was not laid out whole"
    if not isinstance(got, dict):
        return None
    at = [f"{w} px ({got[str(w)]} px)" for w in WIDTHS if isinstance(got.get(str(w)), int) and got[str(w)] > w]
    return f"{row.get('page')} {row.get('route')} wider than the window at {', '.join(at)}" if at else None


def reach_url(settings: Path | None = None) -> str | None:
    """`reach.url` from `settings.yml`, or None: absent, malformed, or the file unreadable."""
    try:
        from sessionorc import settings as settings_mod

        reach = settings_mod.reach(settings_mod.load(settings))
    except Exception:  # the reach loads fail nothing, and so does not reading them
        return None
    return (reach or {}).get("url") or None


def ao_once(ao: str, args: tuple[str, ...], bound: float = AO_BOUND) -> tuple[str, Any, float]:
    """One `ao` read cut at `bound`: `(kind, what, seconds)`, kind `ok` (what: its JSON), `slow` (no answer within
    the bound), `down` (exit 3, the host agent not answering; what: its last line) or `bad` (what: why)."""
    cmd = f"ao {' '.join(args)}"
    t0 = time.monotonic()
    try:
        p = subprocess.run([ao, *args], capture_output=True, text=True, timeout=bound, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "slow", f"{cmd}: no answer within {bound:g} s", bound
    except OSError as e:
        return "bad", f"{cmd}: {e}", time.monotonic() - t0
    secs = time.monotonic() - t0
    if p.returncode != 0:
        last = next((ln for ln in reversed((p.stderr or p.stdout).splitlines()) if ln.strip()), "")
        return ("down" if p.returncode == DOWN else "bad"), f"{cmd} exited {p.returncode}: {last}", secs
    try:
        return "ok", json.loads(p.stdout), secs
    except ValueError:
        return "bad", f"{cmd}: its output is not JSON", secs


def commit_of(read: Any) -> str | None:
    """`ao service status --json`'s `build.built_from.commit`, or None."""
    b = read.get("build") if isinstance(read, dict) else None
    frm = b.get("built_from") if isinstance(b, dict) else None
    commit = frm.get("commit") if isinstance(frm, dict) else None
    return commit if isinstance(commit, str) and commit else None


def build_check(sha: str | None, read: Any) -> str:
    """The running host agent's build — `ao service status --json`'s `build.built_from.commit` — against
    the promoted commit (design §6 *The smoke*, TD-1041): `check` reads the installed copy, so a run that
    installed and then failed its restart reads its commit with the old units serving. Returns the log
    line; raises Failed on another build, or on none. Skipped with no `sha` (a smoke run by hand)."""
    if not sha:
        return "build check skipped: no SHIFTLEAD_PROMOTE_SHA (a smoke run by hand)"
    commit = commit_of(read)
    if commit is None:
        raise Failed("running build unknown")
    if commit != sha:
        raise Failed(f"running build {commit[:7]} is not the promoted {sha[:7]}")
    return f"running build {commit[:7]} is the promoted one"


def reading(frm: str | None, sha: str | None, path: Path) -> dict[str, Any] | None:
    """The reading before the install, or None: none is taken where `from` is empty or the promoted commit
    itself, and a file absent, unreadable, or of another `from` (a smoke run by hand) is none."""
    if not frm or frm == sha:
        return None
    try:
        r = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(r, dict) or r.get("from") != frm:
        return None
    return {"loads": r.get("loads") if isinstance(r.get("loads"), dict) else {}} | {
        "ao": r.get("ao") if isinstance(r.get("ao"), dict) else {},
        # the browser half's reading (TD-3096): absent, as with no smoke venv when it was taken, is {}
        "browser": r.get("browser") if isinstance(r.get("browser"), dict) else {},
    }


def before_browser(python: Path, base: str, bound: float = PAGE_BOUND) -> dict[str, float | None] | None:
    """`--before`'s browser half (TD-3096): this script under the smoke venv's `python` with `--browser --once`, cut
    at `5 × bound + BROWSER_SLACK`, a line a page. `{route: seconds}` where its `load` fired within the bound with no
    script error, null where it did not fire, the route left out where the load failed another way or a script error
    was caught; None (no reading) where there is no venv or it cannot start a browser. Cut short, it keeps the rows
    it printed."""
    if not python.exists():
        print(f"before: {SKIPPED}", flush=True)
        return None
    argv = [str(python), str(Path(__file__).resolve()), "--browser", base, "--bound", f"{bound:g}", "--once"]
    timeout = len(PAGES) * bound + BROWSER_SLACK
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        out, err, code = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err, code = "", None
        print(f"before: the browser half was cut at {timeout:g} s", flush=True)
    except OSError as e:
        print(f"before: browser half skipped: {e}", flush=True)
        return None
    if code == UNAVAILABLE:
        last = (err.strip().splitlines() or ["no output"])[-1]
        print(f"before: browser half skipped: the smoke venv cannot start a browser ({last})", flush=True)
        return None
    got: dict[str, float | None] = {}
    for r in _rows(out):
        page, route, secs = r.get("page"), str(r.get("route")), r.get("load")
        if r.get("slow"):
            got[route] = None
        elif not r.get("error") and isinstance(secs, int | float):
            got[route] = round(secs, 2)
        said = f"{secs:.1f} s" if route in got and secs is not None else r.get("error") or "no reading"
        print(f"before browser {page} {route} · {said}", flush=True)
    if code not in (None, 0):
        print(f"before: the browser half exited {code}: " + (err.strip().splitlines() or ["no output"])[-1], flush=True)
    return got


def before(
    *,
    unit: Path = UNIT,
    venv: Path = SMOKE_VENV,
    ao: str | None = None,
    frm: str | None = None,
    sha: str | None = None,
    out: Path | None = None,
    bound: float = PAGE_BOUND,
    ao_bound: float = AO_BOUND,
) -> int:
    """`--before`: against the copy still live, each page loaded once and each `ao` read made once under the smoke's
    bounds, a line each, then the browser half last (`before_browser`), and `{from, at, loads, ao, browser}` written
    to `out` — seconds where it passed the smoke's checks within the bound, null where there was no answer within it,
    the key left out where it failed another way; no `browser` key where the browser half was skipped. No retry, no
    wait for the port. Reads nothing where `frm` is empty or is `sha`. Exits 0 always."""
    try:
        if not frm or frm == sha:
            print("no reading before the install: the copy live may be the build under test", flush=True)
            return 0
        ao = ao or str(Path(sys.executable).with_name("ao"))
        base = base_of(*address(unit))
        loads: dict[str, float | None] = {}
        for page, route in PAGES:
            got = timed_fetch(base, page, route, bound)
            print(f"before {line_of(got)}" + (f" · {got['why']}" if got["why"] else ""), flush=True)
            if got["slow"]:
                loads[route] = None
            elif not got["why"]:
                loads[route] = round(got["total"], 2)
        reads: dict[str, float | None] = {}
        for args in AO_READS:
            cmd = f"ao {' '.join(args)}"
            kind, what, secs = ao_once(ao, args, ao_bound)
            print(f"before {cmd} · " + (f"{secs:.2f} s" if kind == "ok" else str(what)), flush=True)
            if kind == "slow":
                reads[cmd] = None
            elif kind == "ok":
                reads[cmd] = round(secs, 2)
        doc: dict[str, Any] = {"from": frm, "at": datetime.now(UTC).isoformat(timespec="seconds")}
        doc |= {"loads": loads, "ao": reads}
        try:
            seen = before_browser(venv / "bin" / "python", base, bound)
        except Exception as e:  # the browser half's fault never costs the HTTP reading
            print(f"before: browser half skipped: {type(e).__name__}: {e}", flush=True)
            seen = None
        if seen is not None:
            doc["browser"] = seen
        (out or Path.cwd() / BEFORE_FILE).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        print(f"the reading before the install is written for {frm[:7]}", flush=True)
    except Exception as e:  # nothing it reads stops the install
        print(f"no reading before the install: {type(e).__name__}: {e}", flush=True)
    return 0


def host_load(proc: Path, cpus: int | None, units: dict[str, dict[str, str]] | None) -> str:
    """*host: load L on N CPUs, swap S GB used, agent M of X GB*, each part dropped when unread; '' when none is."""
    parts = []
    try:
        la = float((proc / "loadavg").read_text().split()[0])
        parts.append(f"load {la:.1f}" + (f" on {cpus} CPUs" if cpus else ""))
    except (OSError, ValueError, IndexError):
        pass
    try:
        mem = {}
        for ln in (proc / "meminfo").read_text().splitlines():
            k, _, v = ln.partition(":")
            mem[k.strip()] = int(v.split()[0])
        parts.append(f"swap {(mem['SwapTotal'] - mem['SwapFree']) / 2**20:.1f} GB used")
    except (OSError, ValueError, IndexError, KeyError):
        pass
    agent = (units or {}).get(UNITS[0][0]) or {}
    cur, top = agent.get("MemoryCurrent", ""), agent.get("MemoryMax", "")
    if cur.isdigit() and top.isdigit():
        parts.append(f"agent {int(cur) / 2**30:.1f} of {int(top) / 2**30:.3g} GB")
    return "host: " + ", ".join(parts) if parts else ""


class Smoke:
    """One run: its clock, its reading before the install, its units reader, and what it told."""

    def __init__(
        self,
        *,
        ao: str,
        sha: str | None,
        before: dict[str, Any] | None,
        bound: float,
        ao_bound: float,
        pause: float,
        deadline: float,
        systemctl: str,
        units_bound: float,
        proc: Path,
        cpus: int | None,
        settle: float,
    ) -> None:
        self.ao, self.sha, self.before = ao, sha, before
        self.bound, self.ao_bound, self.pause = bound, ao_bound, pause
        self.end = time.monotonic() + deadline
        self.systemctl, self.units_bound, self.units_dead = systemctl, units_bound, False
        self.proc, self.cpus = proc, cpus
        self.settle, self.up = settle, 0.0  # `up`: when the UI's port answered
        self.told: list[str] = []
        self.retried: set[str] = set()  # the routes whose one retry is spent, across both halves
        self.last_units: dict[str, dict[str, str]] | None = None

    # the clock
    def fits(self, secs: float) -> bool:
        return time.monotonic() + secs <= self.end

    def left(self) -> float:
        return self.end - time.monotonic()

    # the home's start
    def settle_left(self) -> float:
        return max(0.0, self.up + self.settle - time.monotonic())

    def settling(self) -> bool:
        """Whether a try after the pause still begins while the home is settling (design §6 *This repo's smoke*)."""
        return time.monotonic() + self.pause <= self.up + self.settle

    def tell_settled(self, what: str, secs: float, at: float | None = None) -> None:
        """One that got no answer and then did, on a try that spent nothing: told, `at` seconds after the UI (now)."""
        after = time.monotonic() - self.up if at is None else at
        answered = f"answered in {secs:.1f} s, {after:.0f} s after the UI"
        self.tell(f"{what} slow while the home started: {answered}", slow_load=False)

    # the units and the host's load
    def units(self) -> tuple[dict[str, dict[str, str]] | None, str | None]:
        """`systemctl --user show` of `UNITS`: `(each unit's properties, None)` or `(None, why not read)`. After a
        call that got no answer within its bound, no other is made."""
        if self.units_dead:
            return None, f"no answer within {self.units_bound:g} s"
        props = "LoadState,ActiveState,Result,MemoryCurrent,MemoryMax"
        cmd = [self.systemctl, "--user", "show", *(u for u, _ in UNITS), "-p", props]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=self.units_bound, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            self.units_dead = True
            return None, f"no answer within {self.units_bound:g} s"
        except OSError as e:
            return None, f"no systemctl ({e.strerror or e})"
        if p.returncode != 0:
            last = next((ln for ln in reversed((p.stderr or p.stdout).splitlines()) if ln.strip()), "")
            return None, f"systemctl exited {p.returncode}" + (f": {last}" if last else "")
        blocks = [b for b in re.split(r"\n\s*\n", p.stdout.strip()) if b.strip()]
        got: dict[str, dict[str, str]] = {}
        for (unit, _), block in zip(UNITS, blocks, strict=False):
            got[unit] = dict(ln.split("=", 1) for ln in block.splitlines() if "=" in ln)
        if len(got) != len(UNITS) or any(
            k not in got[u] for u, _ in UNITS for k in ("LoadState", "ActiveState", "Result")
        ):
            return None, "its properties are missing"
        self.last_units = got
        return got, None

    def load_line(self) -> str:
        return host_load(self.proc, self.cpus, self.last_units)

    def with_load(self, line: str) -> str:
        load = self.load_line()
        return f"{line} — {load}" if load else line

    def units_say(self) -> str:
        """Read the units before a failure or a slow line: raises NoVerdict where one was stopped by hand; returns
        what the line adds — the state of a unit that is down by itself, *units not read: …*, or ''."""
        got, why = self.units()
        if got is None:
            return f" — units not read: {why}"
        for unit, name in UNITS:
            u = got[unit]
            if u["LoadState"] == "loaded" and u["ActiveState"] == "inactive" and u["Result"] == "success":
                raise NoVerdict(f"{name} was stopped by hand")
        for unit, name in UNITS:
            u = got[unit]
            if u["LoadState"] != "loaded":
                return f" — {name} is not loaded ({u['LoadState']})"
            if u["Result"] == "oom-kill":
                return f" — {name} was killed out of memory (Result=oom-kill, {u['ActiveState']})"
            if u["ActiveState"] == "failed":
                return f" — {name} failed (Result={u['Result']})"
            if u["ActiveState"] in ("activating", "deactivating", "reloading"):
                return f" — {name} is restarting ({u['ActiveState']})"
        return ""

    def fail(self, why: str, slow: bool = False) -> Failed:
        """The failure to raise, the units read first (a stop by hand raises NoVerdict)."""
        said = self.units_say()
        return Failed(self.with_load(why + said) if slow else why + said)

    def tell(self, line: str, slow_load: bool = True) -> None:
        """Tell something slow, the units read first: a unit down by itself fails it, named."""
        said = self.units_say()
        if said and not said.startswith(" — units not read"):
            raise Failed(self.with_load(line + said) if slow_load else line + said)
        line = self.with_load(line + said) if slow_load else line + said
        print(f"told: {line}", flush=True)
        if not any(t.split(" — ")[0] == line.split(" — ")[0] for t in self.told):  # a page's later load: told once
            self.told.append(line)

    def cannot(self, line: str) -> Exception:
        """No verdict, the units read first: a stop by hand says so, a unit down by itself fails, named."""
        said = self.units_say()
        if said and not said.startswith(" — units not read"):
            return Failed(self.with_load(line + said))
        return NoVerdict(self.with_load(line + said))

    def stop_unreached(self, names: list[str]) -> None:
        """What the deadline leaves unreached is never passed."""
        raise self.cannot("not reached by the deadline: " + ", ".join(names))

    def before_of(self, kind: str, key: str) -> Any:
        if self.before is None:
            return MISSING
        return self.before[kind].get(key, MISSING)

    def judged_slow(self, what: str, kind: str, key: str, bound: float, twice: bool, verb: str = "no answer") -> None:
        """A load or read past its bound with its retry spent, against the reading before the install: told where
        that got no answer within the bound either, else failed."""
        self._judge(what, self.before_of(kind, key), bound, twice, verb)

    def judged_load(self, page: str, route: str, bound: float, twice: bool) -> None:
        """A browser `load` that did not fire within its bound, its retry spent, judged like against like (TD-3096):
        where the reading has a browser load of the route, that alone decides; else its HTTP load does, null told and
        seconds or none failed as *no browser reading before the install*."""
        what, verb = f"{page} {route}", "its load did not fire"
        if self.before is not None and route in self.before["browser"]:
            self._judge(what, self.before["browser"][route], bound, twice, verb)
            return
        was = self.before_of("loads", route)
        missing = "no reading before the install" if self.before is None else "no browser reading before the install"
        self._judge(what, None if was is None else MISSING, bound, twice, verb, missing)

    def _judge(
        self, what: str, was: Any, bound: float, twice: bool, verb: str, missing: str = "no reading before the install"
    ) -> None:
        if was is None:
            self.tell(f"{what} slow, as before the install ({verb} within {bound:g} s)")
            return
        at = missing if not isinstance(was, int | float) else f"{was:.1f} s before the install"
        again = "twice" if twice else "again, its retry spent"
        raise self.fail(f"{what}: {verb} within {bound:g} s, {again}; {at}", slow=True)

    # a page's HTTP load
    def page_load(self, base: str, page: str, route: str, rest: list[str], out: list[dict[str, Any]]) -> None:
        """One load of a page, tried again for free while the home settles, then retried once a page where slow: its
        last load is put on `out`, a failed one too. Raises on a failure, or where the deadline leaves it (and `rest`)
        unreached."""
        if not self.fits(self.bound):
            self.stop_unreached([page, *rest])
        free = retried = False  # this load's free tries, and whether it spent the page's retry
        while True:
            got = timed_fetch(base, page, route, self.bound)
            if not got["slow"]:
                out.append(got)
                if got["why"]:
                    raise self.fail(got["why"])
                if retried:
                    answered = f"answered in {got['total']:.1f} s on its retry"
                    self.tell(f"{page} {route} slow once: {answered}", slow_load=False)
                elif free:
                    self.tell_settled(f"{page} {route}", got["total"])
                return
            print(f"{line_of(got)} · {got['why']}" + (" (its retry)" if retried else ""), flush=True)
            settling = self.settling()
            if not settling and (retried or route in self.retried):
                out.append(got)
                self.judged_slow(f"{page} {route}", "loads", route, self.bound, twice=retried)
                return
            if not self.fits(self.pause + self.bound):
                self.stop_unreached([f"{page} (its retry)", *rest])
            if settling:
                free = True
            else:
                retried = True
                self.retried.add(route)
            time.sleep(self.pause)

    # an `ao` read
    def ao_read(self, args: tuple[str, ...], rest: list[str], build: bool = False) -> Any:
        """One `ao` read, tried again for free while the home settles where it got no answer, then retried once after
        the pause where past its bound or exiting 3 (and, for the build read, where its JSON has no build): its JSON,
        or None where it is told slow. Raises otherwise."""
        cmd = f"ao {' '.join(args)}"
        pre = "running build unknown — " if build else ""
        free, retried, first = False, False, None
        while True:
            if not self.fits(self.ao_bound):
                self.stop_unreached([f"{cmd} (its retry)" if free or retried else cmd, *rest])
            kind, what, secs = ao_once(self.ao, args, self.ao_bound)
            if kind == "bad":
                raise self.fail(pre + what)
            if kind == "ok" and not (build and commit_of(what) is None):
                print(f"{cmd} · exit 0 · {secs:.2f} s", flush=True)
                if retried and first in ("slow", "down"):
                    self.tell(f"{cmd} slow once: answered in {secs:.1f} s on its retry", slow_load=False)
                elif free and not retried:
                    self.tell_settled(cmd, secs)
                return what
            print(f"{cmd} · " + ("no build in its JSON" if kind == "ok" else str(what)), flush=True)
            # no answer: a null `build` is `ao`'s word that the host agent did not answer it; a `build` with no
            # commit in it is an answer
            unanswered = kind != "ok" or (isinstance(what, dict) and "build" in what and what["build"] is None)
            settling = unanswered and self.settling()
            if retried and not settling:
                break
            if not self.fits(self.pause + self.ao_bound):
                self.stop_unreached([f"{cmd} (its retry)", *rest])
            if settling:
                free = True
            else:
                retried, first = True, kind
            time.sleep(self.pause)
        if kind == "ok":  # JSON with no build, twice
            raise self.fail("running build unknown")
        if kind == "down":  # never told: a stop by hand is 75, else it fails
            raise self.fail(f"{pre}{what}, twice", slow=True)
        was = self.before_of("ao", cmd)
        if was is None and build:
            raise self.cannot(f"{pre}{cmd}: no answer within {self.ao_bound:g} s, twice")
        if build:
            at = f"{was:.1f} s before the install" if isinstance(was, int | float) else "no reading before the install"
            raise self.fail(f"{pre}{cmd}: no answer within {self.ao_bound:g} s, twice; {at}", slow=True)
        self.judged_slow(cmd, "ao", cmd, self.ao_bound, twice=True)
        return None


def browser(
    python: Path,
    base: str,
    bound: float = PAGE_BOUND,
    *,
    pause: float = RETRY_PAUSE,
    retried: set[str] | frozenset[str] = frozenset(),
    timeout: float | None = None,
    settle: float = 0.0,
) -> tuple[list[str], str | None, dict[str, list[float | None]], list[dict[str, Any]], bool]:
    """The browser half, run as this script under `python` (`--browser`), cut at `timeout` (its uncut one where
    None): `(log lines, why or None, each route's DOM ready in seconds, cold load then judged, its rows, whether it
    was cut short)`. A child that outlasts the uncut timeout did not finish; one cut short keeps what it reported.
    `settle`, what is left of `SETTLE` as it starts, is told to the child, and the uncut timeout grows by it."""
    uncut = browser_timeout(bound, pause) + settle
    timeout = uncut if timeout is None else min(timeout, uncut)
    argv = [str(python), str(Path(__file__).resolve()), "--browser", base, "--bound", f"{bound:g}"]
    argv += ["--pause", f"{pause:g}", "--retried", ",".join(sorted(retried)), "--settle", f"{settle:g}"]
    argv += ["--tasks-left", f"{timeout:g}"]  # no task read starts that could end past it
    cut = False
    try:
        # the task reads' profiles are made in a folder of this process's, so a child that is cut leaves none behind
        with smoke_tasks.profiles() as folder:
            argv += ["--profiles", str(folder)]
            p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        out, err, code = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err, code, cut = "", None, True
        rows = _rows(out)
        # once the task reads have begun every page is done: a cut then is the reads', which fail nothing
        if timeout >= uncut and not any("reading_tasks" in r for r in rows):
            why = next((f"{r.get('page')} {r.get('route')}: {r['error']}" for r in rows if r.get("error")), None)
            return [], why or f"the browser half did not finish: {e}", {}, rows, False
    except OSError as e:
        return [], f"the browser half did not finish: {e}", {}, [], False
    if code == UNAVAILABLE:  # told, failing nothing: the build is not what broke
        last = (err.strip().splitlines() or ["no output"])[-1]
        return [
            f"browser half skipped: the smoke venv cannot start a browser ({last}); run scripts/smoke.py --setup"
        ], None, {}, [], False  # fmt: skip
    lines, why, dom = [], None, {}
    rows = _rows(out)
    for r in rows:
        if "widths" in r or "tasks" in r or "reading_tasks" in r:  # its page's own row came before it
            continue
        lines.append(f"browser {r.get('page')} {r.get('route')} · {'ok' if not r.get('error') else r['error']}")
        if r.get("error") and not r.get("slow") and why is None:
            why = f"{r.get('page')} {r.get('route')}: {r['error']}"
        if isinstance(r.get("dom"), list):
            dom[str(r.get("route"))] = [d / 1000 if isinstance(d, int | float) else None for d in r["dom"]]
    if why is None and not cut and code != 0:
        said = f"the browser half exited {code}: " + (err.strip().splitlines() or ["no output"])[-1]
        if any("reading_tasks" in r for r in rows):  # every page is done: the reads' exit fails nothing, as their cut
            lines.append(f"tasks: {said}")
        else:
            why = said
    return lines, why, dom, rows, cut


def _rows(out: str) -> list[dict[str, Any]]:
    rows = []
    for ln in out.splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict):
            rows.append(r)
    return rows


def browse(
    base: str,
    bound: float = PAGE_BOUND,
    pause: float = RETRY_PAUSE,
    retried: set[str] | None = None,
    once: bool = False,
    settle: float = 0.0,
    tasks_left: float | None = None,
    profiles: str | None = None,
) -> int:
    """`--browser`, under the smoke venv: each page loaded twice in headless Chromium, the second with the
    first's cache; one JSON line per page, its `error` an uncaught script error or a load that failed, its `dom`
    each load's DOM ready in milliseconds (None when it was not read), and after it, where the page loaded, a line
    of its `widths`, the document's at each of `WIDTHS`. A `load` that does not fire within `bound` is
    retried once after `pause` where the page's retry is not in `retried` (spent by the HTTP half): `retry` is the
    retry's seconds where it fired, and `slow` true where it did not (or the retry was spent).

    For the first `settle` seconds the home is still starting: a `load` that did not fire, with no script error, is
    tried again after `pause` and spends no retry, where that try begins inside them. A row's `settled` is such a
    load's first that fired: `[its seconds, seconds from the child's start to it]`, else None.

    With `once` (`--once`, the reading before the install's browser half, TD-3096) each page is loaded once, cold,
    with no retry, its row's `load` the seconds from the navigation's start to its `load` event, or None where it did
    not fire within `bound` (`slow`) or the load failed another way.

    With `tasks_left` (`--tasks-left`, the smoke's, never `--once`'s), the Queue's task reads come last
    (`smoke_tasks.smoke_reads`), none that could end past that many seconds from the start; a page that failed, other
    than by being slow, leaves them out, since the build is failed for it at once. Their browsers' profiles are made
    in `profiles` (`--profiles`), else in the temp directory."""
    retried = set(retried or ())
    started = time.monotonic()
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:  # no Playwright, no Chromium: `UNAVAILABLE`, never a failed page
        print(f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}", file=sys.stderr, flush=True)
        return UNAVAILABLE
    failed = False
    try:
        for page, route in PAGES:
            pg = b.new_page()  # a context of its own: cold
            pg.add_init_script(UNSEEN)
            errors: list[str] = []
            pg.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
            if once:
                print(json.dumps(_load_once(pg, page, route, base, bound, errors)), flush=True)
                pg.close()
                continue
            error, dom, slow, retry, settled = None, [], False, None, None
            for _ in range(2):  # cold, then judged
                free = spent = False  # this load's free tries, and whether it spent the page's retry
                while True:
                    t0 = time.monotonic()
                    try:
                        pg.goto(base + route, wait_until="load", timeout=bound * 1000)
                        dom.append(pg.evaluate(DOM_READY))
                    except PlaywrightTimeout as e:
                        twice = ", twice" if spent else ""
                        error = f"load never fired within {bound:g} s{twice}: {str(e).splitlines()[0]}"
                    except PlaywrightError as e:
                        error = f"load failed: {str(e).splitlines()[0]}"
                        break
                    else:
                        error, now = None, time.monotonic()
                        if spent:
                            retry = round(now - t0, 2)
                        elif free and settled is None:
                            settled = [round(now - t0, 2), round(now - started, 2)]
                        break
                    settling = time.monotonic() + pause <= started + settle
                    if settling and errors:  # a script error fails at once
                        slow = True  # so the check below says the script error
                        break
                    if not settling and (spent or route in retried):
                        slow = True
                        break
                    if settling:
                        free = True
                    else:
                        spent = True
                        retried.add(route)
                    time.sleep(pause)
                if error:
                    break
            if errors and (error is None or slow):
                error, slow = f"script error: {errors[0].splitlines()[0]}", False
            row = {"page": page, "route": route, "error": error, "dom": dom, "slow": slow, "retry": retry}
            row["settled"] = settled
            failed = failed or bool(error and not slow)
            print(json.dumps(row), flush=True)
            if not error:  # a row of its own, after the verdict's: no reading of it can cost the page's
                print(json.dumps({"page": page, "route": route, "widths": _widths(pg, bound)}), flush=True)
            pg.close()
        if tasks_left is not None and not once and not failed:
            smoke_tasks.smoke_reads(pw.chromium, base, bound, started + tasks_left, UNSEEN, profiles)
    finally:
        try:
            b.close()
        finally:
            pw.stop()
    return 0


def _widths(pg: Any, bound: float) -> dict[int, int] | None:
    """The loaded page's document width at each of `WIDTHS`, set in turn with no load; what could not be read is left
    out, since it fails nothing. None where the page was not laid out whole within `bound`."""
    try:
        pg.wait_for_function(WHOLE, timeout=bound * 1000)
    except Exception:  # told by `too_wide`, and never failed
        return None
    got = {}
    for w in WIDTHS:
        try:
            pg.set_viewport_size({"width": w, "height": WIDTHS_HIGH})
            got[w] = int(pg.evaluate(DOC_WIDTH))
        except Exception:  # told and never failed, so neither is not reading it
            break
    return got


def _load_once(pg: Any, page: str, route: str, base: str, bound: float, errors: list[str]) -> dict[str, Any]:
    """One cold load for `--once`: its row, `load` the wall clock around `goto(..., wait_until="load")`."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    error, slow, secs = None, False, None
    t0 = time.monotonic()
    try:
        pg.goto(base + route, wait_until="load", timeout=bound * 1000)
        secs = round(time.monotonic() - t0, 2)
    except PlaywrightTimeout as e:
        error, slow = f"load never fired within {bound:g} s: {str(e).splitlines()[0]}", True
    except PlaywrightError as e:
        error = f"load failed: {str(e).splitlines()[0]}"
    if errors:  # the old build's fault is no measure of the new one's speed
        error, slow, secs = f"script error: {errors[0].splitlines()[0]}", False, None
    return {"page": page, "route": route, "error": error, "load": secs, "slow": slow}


def task_pages(routes: list[str] | None) -> tuple[tuple[str, str], ...]:
    """`--page`'s routes as `(name, route)`, the Queue's two where none is given."""
    names = {route: name for name, route in PAGES + smoke_tasks.PAGES}
    return tuple((names.get(r, r), r) for r in routes) if routes else smoke_tasks.PAGES


def tasks_browse(
    base: str,
    bound: float,
    reads: int,
    window: float,
    routes: list[str] | None = None,
    profiles: str | None = None,
) -> int:
    """`--browser --tasks`, under the smoke venv: the reads by hand (`smoke_tasks.by_hand`)."""
    try:
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        b = pw.chromium.launch()
    except Exception as e:
        print(f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}", file=sys.stderr, flush=True)
        return UNAVAILABLE
    try:
        pages = task_pages(routes)
        return smoke_tasks.by_hand(pw.chromium, base, bound, reads, window, os.cpu_count(), pages, profiles)
    finally:
        try:
            b.close()
        finally:
            pw.stop()


def tasks(
    url: str,
    reads: int,
    window: float,
    routes: list[str] | None = None,
    *,
    unit: Path = UNIT,
    venv: Path = SMOKE_VENV,
) -> int:
    """`--tasks`, at a person's or a live check's hand: the reads of `url`, else of the installed UI, under the smoke
    venv's python."""
    python = venv / "bin" / "python"
    if not python.exists():
        print(SKIPPED, flush=True)
        return 1
    argv = [str(python), str(Path(__file__).resolve()), "--browser", url or base_of(*address(unit)), "--tasks"]
    argv += ["--reads", str(reads), "--window", f"{window:g}"]
    argv += [a for route in routes or () for a in ("--page", route)]
    with smoke_tasks.profiles() as folder:
        return subprocess.run(argv + ["--profiles", str(folder)]).returncode


def setup(venv: Path = SMOKE_VENV) -> int:
    """`--setup`, at a person's hand: the smoke venv from the live venv's base interpreter, with Playwright
    and its Chromium headless shell."""
    base = getattr(sys, "_base_executable", None) or sys.executable
    steps = [
        [base, "-m", "venv", str(venv)],
        [str(venv / "bin" / "pip"), "install", "-q", "playwright"],
        [str(venv / "bin" / "python"), "-m", "playwright", "install", "--only-shell", "chromium"],
    ]
    for cmd in steps:
        print("+", " ".join(cmd), flush=True)
        if subprocess.run(cmd).returncode != 0:
            print(f"setup failed at: {' '.join(cmd)}", flush=True)
            return 1
    print(f"the smoke's browser half is set up in {venv}", flush=True)
    return 0


def smoke(
    *,
    unit: Path = UNIT,
    venv: Path = SMOKE_VENV,
    ao: str | None = None,
    reach: str | None = None,
    sha: str | None = None,
    frm: str | None = None,
    before_file: Path | None = None,
    wait_bound: float = WAIT_BOUND,
    bound: float = PAGE_BOUND,
    ao_bound: float = AO_BOUND,
    pause: float = RETRY_PAUSE,
    settle: float = SETTLE,
    deadline: float = DEADLINE,
    systemctl: str = "systemctl",
    units_bound: float = UNITS_BOUND,
    proc: Path = Path("/proc"),
    cpus: int | None = None,
    press_path: Path | None = None,
) -> int:
    """The smoke: prints its log lines, and its verdict as the last line. 0 when everything passed, 1 on a failure,
    `NO_VERDICT` where it cannot judge. `sha` is the promoted commit the running build must be, None to skip that
    check; `frm` the run's `SHIFTLEAD_PROMOTE_FROM`, whose reading before the install is `before_file`'s."""
    s = Smoke(
        ao=ao or str(Path(sys.executable).with_name("ao")), sha=sha,
        before=reading(frm, sha, before_file or Path.cwd() / BEFORE_FILE),
        bound=bound, ao_bound=ao_bound, pause=pause, deadline=deadline,
        systemctl=systemctl, units_bound=units_bound, proc=proc, cpus=cpus or os.cpu_count(), settle=settle,
    )  # fmt: skip
    loads: list[dict[str, Any]] = []  # each page's two loads, printed once the browser half's DOM ready is in
    dom: dict[str, list[float | None]] = {}

    def dom_at(route: str, i: int) -> float | None:  # the browser half's DOM ready of a page's load i
        d = dom.get(route) or []
        return d[i] if i < len(d) else None

    def loads_out() -> None:
        for i, got in enumerate(loads):
            print(line_of(got, dom_at(got["route"], i % 2), cold=i % 2 == 0), flush=True)
        loads.clear()

    python = venv / "bin" / "python"
    reads = [a for a in AO_READS if not (sha and a == SERVICE_READ)]
    try:
        print(
            "a reading before the install"
            if s.before is not None
            else "no reading before the install" + (" (none is taken for this run)" if not frm or frm == sha else ""),
            flush=True,
        )
        host, port = address(unit)
        base = base_of(host, port)
        why = wait_for(host, port, wait_bound)
        if why:
            raise s.fail(why, slow=True)
        s.up = time.monotonic()
        print(f"the UI answers on {host}:{port}", flush=True)
        later = [p for p, _ in PAGES] + (["reach"] if reach else []) + [f"ao {' '.join(a)}" for a in reads]
        later += ["the browser half"] if python.exists() else []
        if sha:  # the running build first, so the deadline never leaves it unreached (TD-2513)
            got = s.ao_read(SERVICE_READ, later, build=True)
            try:
                print(build_check(sha, got), flush=True)
            except Failed as e:
                raise s.fail(str(e)) from None
        else:
            print(build_check(sha, None), flush=True)
        for n, (page, route) in enumerate(PAGES):
            rest = later[n + 1 :]
            for _ in range(2):  # cold, then judged (§4.5 *Page loads*)
                s.page_load(base, page, route, rest, loads)
        later = later[len(PAGES) :]
        if reach:
            if not s.fits(bound * len(REACH_PAGES)):
                s.stop_unreached(later)
            for page, route in REACH_PAGES:
                line, why = load(reach.rstrip("/"), page, route, bound)
                print(f"reach {line}", flush=True)
                if why:
                    s.told.append(f"reach refused {route}: {why.split(': ', 1)[-1]}")
                    print(f"reach (fails nothing): {why}", flush=True)
            later = later[1:]
        for args in reads:
            later = later[1:]
            s.ao_read(args, later)
        if python.exists():
            if not s.fits(bound):
                s.stop_unreached(["the browser half"])
            began = time.monotonic() - s.up  # the child counts from its own start
            lines, why, dom, rows, cut = browser(
                python, base, bound, pause=pause, retried=s.retried, timeout=s.left(), settle=s.settle_left()
            )
            for line in lines:
                print(line, flush=True)
            s.told += [ln.split(" (", 1)[0] for ln in lines if ln.startswith("browser half skipped")]
            if why:
                raise s.fail(why)
            for r in rows:
                page, route = str(r.get("page")), str(r.get("route"))
                if isinstance(r.get("retry"), int | float):
                    s.tell(f"{page} {route} slow once: its load fired in {r['retry']:.1f} s on its retry", False)
                if isinstance(settled := r.get("settled"), list) and not r.get("error"):  # beside a retry's, as HTTP's
                    s.tell_settled(f"{page} {route}", settled[0], began + settled[1])
                if r.get("slow"):
                    twice = "twice" in str(r.get("error"))
                    s.judged_load(page, route, bound, twice)
            if cut:
                done = {r.get("route") for r in rows}
                if left_out := [f"the browser half's {p}" for p, rt in PAGES if rt not in done]:
                    s.stop_unreached(left_out)
            s.told += [w for r in rows if (w := too_wide(r))]
            if any("reading_tasks" in r for r in rows):
                lines, busy = smoke_tasks.judge(rows, s.cpus)
                for line in lines:
                    print(line, flush=True)
                s.told += busy
        else:
            s.told.append(SKIPPED)
            print(SKIPPED, flush=True)
        over = [o for got in loads[1::2] if (o := over_budget(got, dom_at(got["route"], 1)))]
        loads_out()
        s.told[:0] = over  # a page over its budget is told first, and fails nothing
        presses = slow_presses(press_path or press_file())
        presses += slow_rows(rows_file(press_path or press_file()))  # the rows' build, after the presses (TD-3217)
        for line in presses:
            print(line, flush=True)
        s.told[len(over) : len(over)] = presses  # a control whose presses are slow is told after them (TD-3191)
    except Failed as e:
        loads_out()
        print(f"smoke failed: {e}", flush=True)
        return 1
    except NoVerdict as e:
        loads_out()
        print(f"smoke could not judge: {e}", flush=True)
        return NO_VERDICT
    print("smoke passed" + "".join(f"; {t}" for t in s.told), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="smoke.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--setup", action="store_true", help=f"make the browser half's venv in {SMOKE_VENV}")
    ap.add_argument("--before", action="store_true", help=f"the reading before the install, into {BEFORE_FILE}")
    ap.add_argument("--browser", metavar="URL", help=argparse.SUPPRESS)  # the child's own mode
    ap.add_argument("--bound", type=float, default=PAGE_BOUND, help=argparse.SUPPRESS)
    ap.add_argument("--pause", type=float, default=RETRY_PAUSE, help=argparse.SUPPRESS)
    ap.add_argument("--retried", default="", help=argparse.SUPPRESS)
    ap.add_argument("--settle", type=float, default=0.0, help=argparse.SUPPRESS)
    ap.add_argument("--once", action="store_true", help=argparse.SUPPRESS)  # `--before`'s browser half
    ap.add_argument("--tasks-left", type=float, default=None, help=argparse.SUPPRESS)
    ap.add_argument("--tasks", nargs="?", const="", metavar="URL", help="read the Queue's long tasks, then exit")
    ap.add_argument(
        "--page", action="append", metavar="ROUTE", help="with --tasks: a page to read in the Queue's place"
    )
    ap.add_argument("--profiles", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--reads", type=int, default=smoke_tasks.HAND_READS, help="with --tasks: reads of each page")
    window = smoke_tasks.HAND_WINDOW
    ap.add_argument("--window", type=float, default=window, help="with --tasks: seconds after the first paint")
    args = ap.parse_args(argv)
    if args.setup:
        return setup()
    if args.browser and args.tasks is not None:
        return tasks_browse(args.browser, args.bound, args.reads, args.window, args.page, args.profiles)
    if args.browser:
        retried = {r for r in args.retried.split(",") if r}
        left = args.tasks_left
        return browse(
            args.browser, args.bound, args.pause, retried, args.once,
            settle=args.settle, tasks_left=left, profiles=args.profiles,
        )  # fmt: skip
    if args.tasks is not None:
        return tasks(args.tasks, args.reads, args.window, args.page)
    sha = os.environ.get("SHIFTLEAD_PROMOTE_SHA") or None
    frm = os.environ.get("SHIFTLEAD_PROMOTE_FROM") or None
    if args.before:
        return before(frm=frm, sha=sha)
    return smoke(reach=reach_url(), sha=sha, frm=frm)


if __name__ == "__main__":
    sys.exit(main())
