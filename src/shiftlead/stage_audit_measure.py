"""The home measures an audit's coverage before its session starts (design §4.9c *Coverage finds the changed lines no
test runs*, TD-3040).

At the start act under `coverage:` the run record is written with its base, `measure: queued`, `measure_by` (the host
agent's own start, `AGENT_START`) and no holder (`stage_audit.queued`), and `measure` runs in a thread of its own: it
waits for a suite slot as the home's runs do (§6 *Suites at once*, agent-cadence's `suite_slot.take`), writes `measure:
running` and `slot_at` once it holds one, checks the repo out detached at the base in its own tree
(`~/.shiftlead/audits/<team>/<audit>/tree`), runs each tool's `run` there with `SHIFTLEAD_COVERAGE_REPORT` naming the
file it writes and the held slot's `env()` marking a suite it starts as nested, parses and resolves the reports
(`coverage`), frees the slot, writes the result beside the tree (`coverage.json`) and `measure: done` with the figures
on the record. The next pass starts the session, told the
figures and the result's path.

A tool outlives a host agent that restarts under it, so its pid and start time are kept beside its report while it
runs (`<tool>.run.json`), and a measure first ends a run an earlier host agent left there (`end_earlier`, TD-3202).

A tool that cannot answer (its command fails or outlasts its timeout, its report does not parse or lists no lines,
none of its names resolves, a file two tools match, a changed file no tool takes while `unlisted` is `ask`) ends the
run `other` before any session starts, with its notice on its record (`stage_audit_end.end_other`, §4.4b). Every write
first reads the record again and writes only where it is still this measure (`stage_audit.same_measure`): one begun
again meanwhile is the newer measure's.
"""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import json
import logging
import os
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import ownscope, paths, suites
from shiftlead import coverage as cov
from shiftlead import stage_audit
from shiftlead.stagerecord import StageStore

log = logging.getLogger(__name__)
AGENT_START = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")  # this host agent's own start: a measure's `measure_by`
RESULT = "coverage.json"
RUN = ".run.json"  # a running tool's pid and start time, beside its report
OUTPUT = ".output"  # what a tool printed, beside its report (TD-3203)
OUTPUT_KEEP = 256 * 1024  # bytes of each stream's tail kept
GIT_TIMEOUT = 120.0
MEMORY = "8G"  # a tool's own limit: this repo's suite under coverage peaked at 4.6 GB (2026-12-12)


def place(team: str, key: str, home: Path | None = None) -> Path:
    """The audit's own directory on the home, `~/.shiftlead/audits/<team>/<audit>`: its tree and its result."""
    return (home or paths.home()) / "audits" / team / key


@dataclass(frozen=True)
class MeasureReach:
    """How a measure reaches the world. `take_slot(what)` waits for a suite slot and returns it (an object with
    `release()`), or None for a run uncounted; `files_at(base)` the repo's files at the base; `diff(a, b)` `git diff
    -U0 a b`; `checkout(tree, base)` the tree detached at the base; `run_tool(tool, tree, report, slot_env)` runs a
    tool with the held slot's `env()` in its environment, so a suite it starts is nested and takes no second slot
    (agent-cadence's `CADENCE_SUITE_SLOT`), raising `coverage.Unanswered` where its command fails or outlasts its
    timeout; `other(run, reason)` ends the run `other`
    with the person's notice (where the record is still `run`'s measure)."""

    take_slot: Callable[[str], Any]
    files_at: Callable[[str], list[str]]
    diff: Callable[[str, str], str]
    checkout: Callable[[Path, str], None]
    run_tool: Callable[[cov.Tool, Path, Path, Mapping[str, str]], None]
    other: Callable[[Mapping[str, Any], str], Any]


def measure(
    store: StageStore,
    team: str,
    key: str,
    cfg: cov.Config,
    record: Mapping[str, Any],
    r: MeasureReach,
    *,
    home: Path | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any] | None:
    """Measure the run `record` names and write how it went; returns the record as written, or None where the record
    had moved on (another measure's, or the run already ended)."""
    left = end_earlier(place(team, key, home))
    if left:
        r.other(record, left)
        return None
    slot = r.take_slot(f"audit {team}/{key}")
    slot_env: dict[str, str] = dict(slot.env()) if slot is not None and hasattr(slot, "env") else {}
    try:
        with store.locked():
            cur = store.audit(team, key)
            if not stage_audit.same_measure(cur, record) or (cur or {}).get("measure") != "queued":
                return None
            running = stage_audit.measure_running(cur or {}, now())
            store.put_audit(team, key, running, again=True)
        try:
            got = _measure(cfg, running, place(team, key, home), r, slot_env)
        except cov.Unanswered as e:
            r.other(running, str(e))
            return None
        except Exception as e:  # noqa: BLE001 — a measure that breaks is the run's `other`, never the thread's crash
            log.exception("the measure of audit %s/%s failed", team, key)
            r.other(running, f"the measure failed: {e}")
            return None
    finally:
        if slot is not None:
            slot.release()
    with store.locked():
        cur = store.audit(team, key)
        if not stage_audit.same_measure(cur, running) or (cur or {}).get("measure") != "running":
            return None
        done = stage_audit.measure_done(cur or {}, got)
        store.put_audit(team, key, done, again=True)
    return done


def end_earlier(at: Path) -> str | None:
    """End each tool an earlier host agent left running for this audit, so no two suites share its tree and its report
    (design §4.9c *A tool outlives a host agent that restarts under it*, TD-3202); why not, where one would not end."""
    for f in sorted(at.glob(f"*{RUN}")):
        try:
            kept = json.loads(f.read_text(encoding="utf-8"))
            pid, start = int(kept["pid"]), int(kept["start"])
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("%s names no run that can be read: nothing is ended for it", f)
        else:
            if not ownscope.end(pid, start):
                return f"{f.name.removesuffix(RUN)}'s run from before the host agent restarted could not be ended"
        f.unlink(missing_ok=True)
    return None


def _keep_run(report: Path, pid: int) -> Path:
    """The running tool's pid and start time, written beside its report; a write that fails leaves the tool running."""
    f = report.with_suffix(RUN)
    tmp = f.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({"pid": pid, "start": suites.proc_start(pid)}) + "\n", encoding="utf-8")
        tmp.replace(f)
    except OSError:
        log.exception("the run of %s was not kept: a restart of the host agent would leave it running", report.stem)
    return f


def _measure(
    cfg: cov.Config, run: Mapping[str, Any], at: Path, r: MeasureReach, slot_env: Mapping[str, str]
) -> dict[str, Any]:
    """The figures of `run`'s range, the result written beside the tree; raises `coverage.Unanswered`."""
    base = str(run["base"])
    read_from = str(run.get("read_from") or base)
    files = r.files_at(base)
    changed = cov.changed_lines(r.diff(read_from, base))
    known = set(files)
    changed = {p: v for p, v in changed.items() if p in known}
    assigned = cov.assign(cfg, files, changed)
    tree = at / "tree"
    at.mkdir(parents=True, exist_ok=True)
    r.checkout(tree, base)
    reports: dict[str, dict[str, cov.Lines]] = {}
    unresolved = 0
    for tool in cfg.tools:
        mine = assigned.by_tool.get(tool.name) or ()
        if not mine:
            continue  # a tool that matches no measured file is not run
        out = at / f"{tool.name}.report"
        out.unlink(missing_ok=True)
        r.run_tool(tool, tree, out, slot_env)
        try:
            text = out.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raise cov.Unanswered(f"{tool.name} wrote no report at ${cov.REPORT_ENV}") from None
        try:
            if tool.format == "cobertura":
                roots, names = cov.cobertura(text)
            else:
                roots, names = None, cov.lcov(text)
        except ValueError as e:
            raise cov.Unanswered(f"{tool.name}'s {tool.format} report does not parse: {e}") from None
        if not any(names.values()):
            raise cov.Unanswered(f"{tool.name}'s report lists no lines")
        resolved, stray = cov.resolve(names, str(tree), mine, roots)
        if not resolved:
            raise cov.Unanswered(
                f"none of {tool.name}'s report's file names resolves to a measured file (the first: {stray[0]})"
            )
        unresolved += len(stray)
        reports[tool.name] = resolved
    result = cov.measured(cfg, assigned, reports, changed)
    result.update({"unresolved": unresolved, "base": base, "read_from": read_from})
    path = at / RESULT
    path.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {
        "figures": result["figures"],
        "tools": result["tools"],
        "below": result["below"],
        "uncovered_lines": sum(len(v) for v in result["uncovered"].values()),
        "ignored": result["ignored"],
        "unlisted": result["unlisted"],
        "unresolved": unresolved,
        "result": str(path),
    }


def result_of(run: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The result file a run's measure wrote, read; None where it has none or it cannot be read."""
    where = ((run or {}).get("coverage") or {}).get("result")
    if not where:
        return None
    try:
        got = json.loads(Path(str(where)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) else None


# the world, as the home reaches it


def _git(root: Path | str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False
    )


def files_at(root: Path | str) -> Callable[[str], list[str]]:
    def read(base: str) -> list[str]:
        cp = _git(root, "ls-tree", "-r", "--name-only", base)
        if cp.returncode != 0:
            raise cov.Unanswered(f"the files at {base[:12]} could not be read")
        return [line for line in cp.stdout.splitlines() if line]

    return read


def diff(root: Path | str) -> Callable[[str, str], str]:
    def read(a: str, b: str) -> str:
        if a == b:
            return ""
        cp = _git(root, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", a, b)
        if cp.returncode != 0:
            raise cov.Unanswered(f"the diff {a[:12]}..{b[:12]} could not be read")
        return cp.stdout

    return read


def checkout(root: Path | str) -> Callable[[Path, str], None]:
    """The measuring tree, a worktree of the home's checkout detached at the base; one already there is moved to it
    and its tracked files put back, its ignored ones (a tool's own environment) kept."""

    def check(tree: Path, base: str) -> None:
        if (tree / ".git").exists():
            cp = _git(tree, "checkout", "-q", "--force", "--detach", base)
            if cp.returncode == 0:
                _git(tree, "clean", "-fdq")
                return
            _git(root, "worktree", "remove", "--force", str(tree))
        _git(root, "worktree", "prune")
        cp = _git(root, "worktree", "add", "-q", "--force", "--detach", str(tree), base)
        if cp.returncode != 0:
            raise cov.Unanswered(f"the measuring tree could not be checked out at {base[:12]}: {cp.stderr.strip()}")

    return check


def run_tool(tool: cov.Tool, tree: Path, report: Path, slot_env: Mapping[str, str]) -> None:
    """A tool's `run` in the tree, in a scope (`ownscope`) and a process group of its own, `SHIFTLEAD_COVERAGE_REPORT`
    naming its report and the measure's slot (`slot_env`) marking a suite it starts as nested; past its timeout the
    scope and the group are killed. Its pid is kept beside the report while it runs (`end_earlier`). What it prints,
    stdout and stderr, is kept beside the report too (`<tool>.output`, TD-3203), the tail of each bounded and the file
    replaced each run, and a command that fails or outlasts its timeout names that file in its reason."""
    env = {**os.environ, **slot_env, cov.REPORT_ENV: str(report)}
    env.pop("SHIFTLEAD_SESSION", None)
    argv, own = ownscope.command(["/bin/sh", "-c", tool.run], env, MEMORY)
    output = report.with_suffix(OUTPUT)
    streams = [report.with_suffix(f"{OUTPUT}.{n}") for n in ("stdout", "stderr")]
    timed_out = False
    try:
        with (
            open(streams[0], "wb") as out,
            open(streams[1], "wb") as err,
            subprocess.Popen(argv, cwd=tree, env=own, stdout=out, stderr=err, start_new_session=True) as p,
        ):
            kept = _keep_run(report, p.pid)
            try:
                p.wait(timeout=tool.timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                ownscope.kill(p.pid)
                with contextlib.suppress(OSError):
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            finally:
                kept.unlink(missing_ok=True)
        said = _keep_output(output, *streams)
    finally:
        for f in streams:
            f.unlink(missing_ok=True)
    where = f"; its output is in {output}" if output.exists() else ""
    if timed_out:
        raise cov.Unanswered(f"{tool.name} outlasted its timeout of {tool.timeout // 60} minutes{where}")
    if p.returncode != 0:
        raise cov.Unanswered(f"{tool.name}'s command failed (exit {p.returncode}: {said or 'no output'}){where}")


def _tail(f: Path) -> bytes:
    """The last `OUTPUT_KEEP` bytes of `f`, from the start of a line where it was cut."""
    with open(f, "rb") as h:
        size = h.seek(0, os.SEEK_END)
        h.seek(max(0, size - OUTPUT_KEEP))
        data = h.read()
    if size > OUTPUT_KEEP:
        data = b"[... the first %d bytes are not kept]\n" % (size - len(data)) + data.partition(b"\n")[2]
    return data


def _keep_output(output: Path, stdout: Path, stderr: Path) -> str:
    """The tool's output kept in `output`, each stream's tail under a heading of its own, replacing an earlier run's;
    returns stderr's last line (at most 200 characters) for a reason. A write that fails keeps nothing and says so."""
    out, err = _tail(stdout), _tail(stderr)
    lines = err.decode("utf-8", "replace").strip().splitlines()
    tmp = output.with_suffix(f"{OUTPUT}.tmp")
    try:
        tmp.write_bytes(b"== stdout ==\n" + out + b"\n== stderr ==\n" + err)
        tmp.replace(output)
    except OSError:
        log.exception("the output of %s was not kept", output.stem)
        tmp.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
    return lines[-1][:200] if lines else ""


def slot_taker(root: Path | str) -> Callable[[str], Any]:
    """A suite slot taken as the home's runs take one: agent-cadence's `suite_slot.take`, from the repo's pinned tree.
    Where it cannot be loaded the measure runs uncounted, as a run with no slot directory does. It leaves no usage
    line (§6 *Suites at once*): the host agent is not the suite, so a line of its own figures would mislead."""

    def take(what: str) -> Any:
        try:
            from sessionorc import agent_cadence as launcher

            pin = launcher.read_pin(str(root))
            if pin is None:
                return None
            script = Path(launcher.ensure_tree(*pin)) / "files" / "scripts" / "suite_slot.py"
            spec = importlib.util.spec_from_file_location("_cadence_suite_slot", script)
            if spec is None or spec.loader is None:
                return None
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            has = inspect.signature(mod.take).parameters  # audited repos pin different versions
            kw: dict[str, Any] = {"unattended": True} if "unattended" in has else {}
            if "use" in has:  # a line the caller owns, never begun or finished, is never written
                kw["use"] = mod.Use(what, Path(root).name, True)
            return mod.take(what, repo=Path(root).name, sid="", say=log.info, **kw)  # nobody waits on it (TD-3477)
        except Exception:  # noqa: BLE001 — an uncounted measure, said once in the log
            log.exception("no suite slot could be taken for %s: it runs uncounted", what)
            return None

    return take


def spawn(
    store: StageStore, team: str, key: str, cfg: cov.Config, record: Mapping[str, Any], r: MeasureReach
) -> threading.Thread:
    """The measure in a thread of its own, so the pass goes on."""
    t = threading.Thread(
        target=measure, args=(store, team, key, cfg, dict(record), r), name=f"measure-{team}-{key}", daemon=True
    )
    t.start()
    return t
