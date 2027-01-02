#!/usr/bin/env python3
"""Replays the rows' build on one saved set of the home's answers, and times it (design §4.4 *The rows a page draws*,
*What a build costs, and what is not kept*; TD-3410, TD-3411).

    pdm run python scripts/rows_replay.py capture <file>
    pdm run python scripts/rows_replay.py time <file> [--runs N] [--mail N] [--other <checkout>/src]
    pdm run python scripts/rows_replay.py end <file> [--runs N] [--mail N] [--other <checkout>/src]

`capture` runs one build of this checkout's on the live home, by reads alone (`identity.READS` and the few named in
`ALSO_READ`; any other call is refused here, before it is made), and saves each answer in `<file>`, readable by its
owner alone and refused inside a repository, since it holds the home's records. The person inbox and `intake`, which
the home refuses a session, are never asked for: an empty one stands in for each.

`time` builds on that file, nothing pressed and nothing asked of the home: after a first build, one with **nothing
moved**, one after the **largest repo's `n` moved**, its reading the same, and one after **the largest repo's ledger
moved**, its `n` and the title of its first open entry, as a live build that finds a repo moved meets it (TD-3475),
`--runs` times each. It prints each case's median wall and CPU
time, the replay's own copying of the answers (a build is handed each answer afresh, and what it leaves out by `omit`
is left out here) and the build's **own work**, its wall less that copying; then each named part's median. With
`--other`, a second checkout's `src` is read the same way, run for run in turn, each in a process of its own, and the
two checkouts' rows are compared, without the words a clock moves. `--mail` stands that many made-up entries in the
person inbox, about open entries of the readings.

`end` times what comes after a build (TD-3411): the checkout's own `RowsKeeper` is handed each reading, the largest
repo's `n` moved, and from there until it has kept it a heartbeat asks the loop to wake every 2 ms. It prints the
longest **stall** of the loop, the most a wake came late, the time to the rows kept, what follows the end's thread
included, and the end's own time, the rows line's `keep_ms`, each its median and its longest over the runs, with the garbage collector off while it reads. `--other` is as for `time`.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import inspect
import json
import os
import pickle
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent.parent / "src"
# reads the build makes that `identity.READS` leaves out, since the home judges their caller or shape
ALSO_READ = frozenset({"settings", "host"})
WHOLE = ("repos", "queue")  # asked for whole, so a checkout that leaves out other parts is replayed on the same file
EXTRA = ("doing_log",)  # what an older checkout's build asks for and this one's does not
# …and for `intake`, which the home refuses a session as it does the person inbox
NO_NOTES = {"rev": 0, "repos": [], "places": [], "unreadable": [], "notes": []}
EMPTY = {"entries": [], "trail": [], "handed": [], "rev": 1, "attention_snoozed": {}, "archived_week": 0}
CASES = ("nothing moved", "largest repo moved", "largest repo's ledger moved")
# what a build answers beside its rows (`find`: a checkout from before TD-4157, read by `--other`)
SAID = ("counts", "whole", "read_ms", "repos_n", "work", "queue", "find", "fleet", "answers")
BEAT = 0.002  # seconds between the heartbeat's wakes, in `end`
# the named parts: the class method or the app module's function a build runs, in both checkouts by the same name
PARTS = {
    "board rows": ("Readings", "board_all"),
    "the Repo page's lists": ("", "lists_reading"),
    "ledger rows": ("Readings", "ledger_view"),
    "state rows": ("Readings", "person_states"),
    "standings": ("", "with_standings"),
    "sections": ("", "inbox_sections"),
    "Later's split": ("", "split_later"),
}


class Refused(Exception):
    """What stops a subcommand: printed as `rows-replay: <why>`, exit 2."""


def key(method: str, params: Mapping[str, Any]) -> str:
    """The file's name for one call; a `WHOLE` one's has no `omit`."""
    said = {k: v for k, v in params.items() if not (method in WHOLE and k == "omit")}
    return json.dumps([method, said], sort_keys=True)


# --- capture ---------------------------------------------------------------------------------------------------------


def in_repository(path: Path) -> bool:
    return any((d / ".git").exists() for d in path.resolve().parents)


async def capture(call: Callable[..., Any]) -> dict[str, Any]:
    """One build's answers by `key`, through `call`; the person inbox stood in for and no call but a read made."""
    from sessionorc.identity import READS
    from shiftlead.ui import app as ui

    got: dict[str, Any] = {}
    refused: list[str] = []

    async def keep(method: str, **params: Any) -> Any:
        if method == "inbox":
            return json.loads(json.dumps(EMPTY))
        if method == "intake":
            return json.loads(json.dumps(NO_NOTES))
        if method not in READS | ALSO_READ:
            refused.append(method)
            raise Refused(f"the build called {method}, which is not a read this script knows")
        params = {k: v for k, v in params.items() if not (method in WHOLE and k == "omit")}
        answer = got[key(method, params)] = await call(method, **params)
        return json.loads(json.dumps(answer))

    await ui.Readings(call=keep).rows_build()
    for method in EXTRA:
        await keep(method)
    if refused:  # a build that set the refusal aside is still no capture
        raise Refused(f"the build called {', '.join(sorted(set(refused)))}, which is not a read this script knows")
    return got


def save(path: Path, got: Mapping[str, Any]) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"), "answers": got}, f)


# --- one checkout's replay -------------------------------------------------------------------------------------------


def stand_in_mail(repos: Mapping[str, Any], fleet: list[dict[str, Any]], n: int, at: str) -> dict[str, Any]:
    """A person inbox of `n` made-up entries about open entries of the readings, from their records, sent `at`."""
    about = [
        f"{r.get('name') or Path(root).name}#{e['id']}"
        for root, r in repos.items()
        if isinstance(r, dict)
        for e in (r.get("ledger") or {}).get("entries") or ()
    ]
    if not about or not fleet:
        return dict(EMPTY)
    kinds = ("ask", "steer", "note", "note", "note", "reply")
    entries = []
    for i in range(n):
        ref, kind = about[i * 7 % len(about)], kinds[i % len(kinds)]
        entries.append(
            {
                "id": f"m-{i:012x}",
                "from": fleet[i % len(fleet)]["id"],
                "to": "person",
                "kind": kind,
                "about": ref,
                "subject": f"Stand-in {i} about {ref}",
                "text": f"Should the build for {ref} go on as it is? " + "The context follows in plain words. " * 8,
                "at": at,
                "answers": ["Go — I'll build it", "Hold — it waits"],
                **({"default": "Go"} if kind == "steer" else {}),
            }
        )
    return {**EMPTY, "entries": entries}


def edit(reading: dict[str, Any], n: int) -> None:
    """The reading's first open entry's title with ` (edit <n>)` after it, where `n` is past 0: what a live build that
    finds a repo moved meets, its content moved and not its `n` alone, so what every repo's ledger rows read beside
    their own is derived again (TD-3475)."""
    entries = (reading.get("ledger") or {}).get("entries") or []
    if n and entries and isinstance(entries[0], dict):
        entries[0] = {**entries[0], "title": f"{entries[0].get('title') or ''} (edit {n})"}


class Replay:
    """One checkout's builds on a captured file: `build` makes one and answers its figures in milliseconds."""

    def __init__(self, answers: Mapping[str, Any], mail: int = 0, at: str = "") -> None:
        from sessionorc import reports
        from shiftlead.ui import app as ui

        self.ui, self.omitted = ui, reports.omitted
        self.answers = {k: pickle.dumps(v, pickle.HIGHEST_PROTOCOL) for k, v in answers.items()}
        repos, fleet = answers[key("repos", {})], answers[key("list", {})]
        self.inbox = pickle.dumps(stand_in_mail(repos, fleet, mail, at) if mail else EMPTY)
        self.largest = max(repos, key=lambda root: len(json.dumps(repos[root])))
        self.moved, self.edited, self.copied, self.rows = 0, 0, 0.0, None
        self.parts: dict[str, float] = {}
        self.lines: list[dict[str, Any]] = []  # the keeper's `rows` lines
        self.missing: set[str] = set()
        self.keeper: Any = None  # the checkout's own, made at the first `end`
        self.handed = 0.0  # when it was handed the reading whose end is timed
        for name, (cls, fn) in PARTS.items():
            at = getattr(ui, cls) if cls else ui
            if (real := getattr(at, fn, None)) is not None:
                setattr(at, fn, self._timed(name, real))
        self.readings = ui.Readings(call=self.call)

    async def call(self, method: str, **params: Any) -> Any:
        t = time.perf_counter()
        try:
            kept = self.inbox if method == "inbox" else self.answers.get(key(method, params))
            if method == "intake":
                kept = pickle.dumps(NO_NOTES)
            if kept is None:
                self.missing.add(method)
                raise LookupError(f"{method} was not captured")
            got = pickle.loads(kept)
            if method == "repos" and isinstance(got[self.largest].get("n"), int):
                got[self.largest]["n"] += self.moved
                edit(got[self.largest], self.edited)
            return self.omitted(got, params["omit"]) if method in WHOLE and params.get("omit") else got
        finally:
            self.copied += time.perf_counter() - t

    def _timed(self, name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def add(t: float, copied: float) -> None:
            self.parts[name] = self.parts.get(name, 0.0) + (time.perf_counter() - t) - (self.copied - copied)

        async def awaited(*a: Any, **k: Any) -> Any:
            t, copied = time.perf_counter(), self.copied
            try:
                return await real(*a, **k)
            finally:
                add(t, copied)

        def run(*a: Any, **k: Any) -> Any:
            t, copied = time.perf_counter(), self.copied
            try:
                return real(*a, **k)
            finally:
                add(t, copied)

        return awaited if inspect.iscoroutinefunction(real) else run

    async def build(self, case: str) -> dict[str, Any]:
        if case in CASES[1:]:
            self.moved += 1
        if case == CASES[2]:
            self.edited += 1
        self.copied, self.parts = 0.0, {}
        gc.collect()  # the last build's garbage is not this one's time
        t, c = time.perf_counter(), time.process_time()
        self.rows = await self.readings.rows_build()
        wall, cpu = time.perf_counter() - t, time.process_time() - c
        ms = {"wall": wall, "cpu": cpu, "copying": self.copied, "own work": wall - self.copied}
        return {k: v * 1e3 for k, v in ms.items()} | {"parts": {k: v * 1e3 for k, v in self.parts.items()}}

    async def end(self) -> dict[str, float]:
        """One build's end by the checkout's keeper: the loop's longest stall and the end's time, in milliseconds."""
        if self.keeper is None:
            from shiftlead.ui import rows

            async def handed() -> dict[str, Any]:
                got, self.rows = self.rows, None  # the keeper's alone, so the reading it replaces is freed in its end
                self.handed = time.perf_counter()
                return got  # type: ignore[return-value]

            ui = self.ui
            # what the app hands the keeper that its end runs, each where this checkout's keeper takes it
            takes = inspect.signature(rows.RowsKeeper).parameters
            ends: dict[str, Any] = {}
            if "of_reading" in takes:
                ends["of_reading"] = ui.reading_step
            if "repo_parts" in takes:
                ends["repo_parts"] = lambda got, queue: ui.listnews.repo_parts(
                    got, queue, got.get("roots") or {}, ui.PERSON
                )
            if "keep" in takes:  # the keeper's `rows` line, for the end's own time as the home's rows file says it
                ends["keep"] = self.lines.append
            self.keeper = rows.RowsKeeper(handed, parts=ui.rows_parts, present=ui.rows_present, **ends)
        await self.build(CASES[1])
        wakes: list[tuple[float, float]] = []  # (when, how late)

        async def beat() -> None:
            while True:
                asked = time.perf_counter()
                await asyncio.sleep(BEAT)
                now = time.perf_counter()
                wakes.append((now, now - asked - BEAT))

        heart = asyncio.create_task(beat())
        gc.collect()
        gc.disable()
        try:
            await asyncio.sleep(5 * BEAT)  # the heartbeat is running
            if not await self.keeper.build_once():
                raise Refused(f"the keeper kept no reading: {self.keeper.error}")
            ended = time.perf_counter()
            while not wakes or wakes[-1][0] <= ended:  # the wake a stall at the very end held back
                await asyncio.sleep(BEAT)
        finally:
            gc.enable()
            heart.cancel()
        stall = max(late for at, late in wakes if at >= self.handed)
        keep = self.lines[-1].get("keep_ms") if self.lines else None
        return {"stall": stall * 1e3, "end": (ended - self.handed) * 1e3} | ({} if keep is None else {"keep": keep})

    def drawn(self) -> Any:
        """The last build's rows as data, without what it says of itself and the words a clock moves."""
        from shiftlead.ui import rows

        kept = {k: v for k, v in (self.rows or {}).items() if k not in SAID}
        return json.loads(json.dumps(rows.unclocked(kept), sort_keys=True, default=str))


async def serve(path: Path, src: Path, mail: int) -> None:
    """One checkout's side of `time` and `end`: a line in is a case, or `end`, a line out its figures; `rows <file>`
    writes the rows."""
    import shiftlead

    if not Path(shiftlead.__file__).resolve().is_relative_to(src):
        raise Refused(f"{shiftlead.__file__} was imported, not {src}'s")
    saved = json.loads(path.read_text(encoding="utf-8"))
    replay = Replay(saved["answers"], mail, saved["at"])  # one `at` for every checkout: their rows are compared
    await replay.build("first")
    say: Callable[[Any], None] = lambda x: print(json.dumps(x), flush=True)  # noqa: E731
    say({"missing": sorted(replay.missing)})
    for line in sys.stdin:
        line = line.strip()
        if line.startswith("rows "):
            Path(line.removeprefix("rows ")).write_text(json.dumps(replay.drawn()), encoding="utf-8")
            say({})
        elif line == "end":
            say(await replay.end())
        else:
            say(await replay.build(line))


# --- time ------------------------------------------------------------------------------------------------------------


class Side:
    """One checkout's process, asked for one thing at a time."""

    def __init__(self, src: Path, path: Path, mail: int) -> None:
        env = {**os.environ, "PYTHONPATH": str(src)}
        argv = [sys.executable, str(Path(__file__).resolve()), "_serve", str(path), str(src), str(mail)]
        self.p = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.missing = self._read()["missing"]

    def _read(self) -> dict[str, Any]:
        line = self.p.stdout.readline()  # type: ignore[union-attr]
        if not line:
            raise Refused("a replay ended early: what it met is above")
        return json.loads(line)

    def ask(self, what: str) -> dict[str, Any]:
        self.p.stdin.write(what + "\n")  # type: ignore[union-attr]
        self.p.stdin.flush()  # type: ignore[union-attr]
        return self._read()

    def end(self) -> None:
        self.p.stdin.close()  # type: ignore[union-attr]
        self.p.wait(timeout=30)


def differs(a: Any, b: Any, at: str = "") -> list[str]:
    """Where two readings of the rows differ, by path."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [x for k in sorted({*a, *b}) for x in differs(a.get(k, "absent"), b.get(k, "absent"), f"{at}.{k}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [x for i, (x1, x2) in enumerate(zip(a, b, strict=True)) for x in differs(x1, x2, f"{at}[{i}]")]
    return [] if a == b else [at or "the whole"]


def sources(other: Path | None) -> dict[str, Path]:
    return {"this": HERE} | ({"other": other.resolve()} if other else {})


def header(srcs: Mapping[str, Path], sides: Mapping[str, Side], runs: int, mail: int, loads: list[float]) -> None:
    print(f"python {sys.version.split()[0]}, {runs} runs each, {mail} stand-in mail, {os.cpu_count()} cores,", end=" ")
    print(f"load average {min(loads):.1f} to {max(loads):.1f}; medians in ms")
    for name, src in srcs.items():
        print(f"  {name}: {src}")
        if sides[name].missing:
            print(f"    not captured, so refused as an older home would: {', '.join(sides[name].missing)}")


def ended(path: Path, runs: int, mail: int, other: Path | None) -> int:
    """`end`: each checkout's builds' ends, run for run in turn."""
    srcs, sides = sources(other), {}
    got: dict[str, list[dict[str, float]]] = defaultdict(list)
    loads = [os.getloadavg()[0]]
    try:
        for name, src in srcs.items():
            sides[name] = Side(src, path, mail)
            sides[name].ask("end")  # the first compares with nothing
        for _ in range(runs):
            for name, side in sides.items():
                got[name].append(side.ask("end"))
            loads.append(os.getloadavg()[0])
    finally:
        for side in sides.values():
            side.end()
    header(srcs, sides, runs, mail, loads)
    print(f"\n{"a build's end":22}{'':8}{'median':>10}{'longest':>10}")
    for figure, said in (("stall", "the loop's stall"), ("end", "to the rows kept"), ("keep", "keep_ms")):
        for name in srcs:
            if took := [r[figure] for r in got[name] if figure in r]:
                print(f"{said:22}{name:8}{statistics.median(took):10.1f}{max(took):10.1f}")
    return 0


def timed(path: Path, runs: int, mail: int, other: Path | None) -> int:
    srcs = sources(other)
    sides: dict[str, Side] = {}
    got: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    same: dict[str, list[str]] = {}
    loads = [os.getloadavg()[0]]
    try:
        for name, src in srcs.items():
            sides[name] = Side(src, path, mail)
        for _ in range(runs):
            for case in CASES:
                for name, side in sides.items():
                    got[case, name].append(side.ask(case))
            loads.append(os.getloadavg()[0])
        if other:
            with tempfile.TemporaryDirectory() as tmp:
                for case in CASES:
                    read = []
                    for name, side in sides.items():
                        side.ask(case)
                        side.ask(f"rows {tmp}/{name}")
                        read.append(json.loads(Path(tmp, name).read_text(encoding="utf-8")))
                    same[case] = differs(*read)
    finally:
        for side in sides.values():
            side.end()
    header(srcs, sides, runs, mail, loads)
    med = lambda xs: statistics.median(xs)  # noqa: E731
    figures = ("wall", "cpu", "copying", "own work")
    print(f"\n{'':30}{'':8}" + "".join(f"{f:>10}" for f in figures))
    for case in CASES:
        for name in srcs:
            row = "".join(f"{med([r[f] for r in got[case, name]]):10.1f}" for f in figures)
            print(f"{case:30}{name:8}{row}")
    for case in CASES:
        print(f"\nby part, {case}" + "".join(f"{n:>10}" for n in srcs))
        for part in PARTS:
            row = "".join(f"{med([r['parts'].get(part, 0.0) for r in got[case, n]]):10.1f}" for n in srcs)
            print(f"  {part:{len(case) + 7}}{row}")
    for case, paths in same.items():
        said = "the same" if not paths else f"DIFFER at {len(paths)}: {', '.join(paths[:8])}"
        print(f"\nrows, {case}: {said}", end="")
    print()
    return 1 if any(same.values()) else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_serve"]:  # `time`'s own child, one a checkout
        try:
            asyncio.run(serve(Path(argv[1]), Path(argv[2]), int(argv[3])))
        except Refused as e:
            print(f"rows-replay: {e}", file=sys.stderr)
            return 2
        return 0
    ap = argparse.ArgumentParser(prog="rows_replay.py", description=__doc__.partition("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture", help="save one build's answers from the live home, by reads alone")
    c.add_argument("file", type=Path)
    for cmd, runs, said in (
        ("time", 12, "time builds on a captured file"),
        ("end", 15, "time what comes after a build, and how long it stops the loop"),
    ):
        t = sub.add_parser(cmd, help=said)
        t.add_argument("file", type=Path)
        t.add_argument("--runs", type=int, default=runs)
        t.add_argument("--mail", type=int, default=0, help="made-up entries in the person inbox")
        t.add_argument("--other", type=Path, help="a second checkout's src, read in turn")
    a = ap.parse_args(argv)
    try:
        if a.cmd in ("time", "end"):
            if a.runs < 1 or a.mail < 0:
                raise Refused("--runs is at least 1 and --mail at least 0")
            if a.other and not (a.other / "shiftlead").is_dir():
                raise Refused(f"{a.other} holds no shiftlead package: name a checkout's src")
            return (timed if a.cmd == "time" else ended)(a.file, a.runs, a.mail, a.other)
        if in_repository(a.file):
            raise Refused(f"{a.file} is inside a repository: the capture holds the home's records")
        if a.file.exists():
            raise Refused(f"{a.file} is there already")
        from sessionorc.client import call_sync

        async def call(method: str, **params: Any) -> Any:
            return await asyncio.to_thread(call_sync, method, **params)

        got = asyncio.run(capture(call))
        save(a.file, got)
        said = ", ".join(sorted({json.loads(k)[0] for k in got}))
        print(f"{len(got)} answers ({said}), {a.file.stat().st_size / 1e6:.1f} MB: {a.file}")
        return 0
    except Refused as e:
        print(f"rows-replay: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.path.insert(0, str(HERE)) if "_serve" not in sys.argv[1:2] else None
    raise SystemExit(main())
