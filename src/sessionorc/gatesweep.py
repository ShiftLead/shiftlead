"""The event runner (design §4.4 *An entry says what it waits for*, TD-1376): once a UTC day the home's tick
sweeps each registered repo that pins agent-cadence and keeps a split ledger.

What the sweep decides is ledgerboard's `sweep()`, called here on the vendored module; the I/O around it is
the home's, as cadence §2.14 lays it out and the pinned `gate_sweep.py --apply` does by hand, with the same
branch names and idempotence rules so a by-hand sweep and the home never write twice:

- **What it reads.** The repo's ledger and archive, its board and every other registered repo's board (with
  their archives), each from its clone's `origin/<default>` as last fetched.
- **The checks.** Each open `event (<name>)` gate's typed check through the pinned `event_checks.py --json`,
  run in a detached worktree of `origin/<default>`; a gate it gives no answer for is left out of `sweep()`'s
  results (never lifted, never filed as broken). A `host-log` gate is answered by the home itself (§4.4 *The
  check*, TD-1388): agent-cadence's reader, `hostlog.py check`, run per gate with the home's own host file,
  in place of whatever `event_checks.py` said of it.
- **The writes**, each from a worktree of its own at `origin/<default>`, never the registered checkout: every
  lift of a pass in one commit and one PR on `lifts/<UTC time>` (§4.4 *The sweep's lifts land together*,
  TD-3509), each written by the pinned `ledger.py lift` and kept only where `ledger.py --check --since` gives no
  new error, the home's entry for it handed to `save` before the push; this repo's board items and closes one PR
  on `sweep/<UTC date>`. The home merges the lifts itself (`agent_lifts`) and no other. A gate the org's own open
  PR already lifts is left out; a closed or merged one holds nothing; a lift that could not be written is an `act`
  item, once; nothing more is filed while an earlier `sweep/` PR is open. Items for another registered repo's
  board go to that repo as one
  PR on `notices/<this repo>-sweep-<UTC date>`, from a worktree of its clone: nothing while an earlier one from
  this repo is open there, no item a notices PR from this repo merged or closed within the re-ask window
  already filed, and nothing on a board more visible than this repo (its items carry this repo's words, an
  `@name` in the PR body in a code span), each said in the run's lines. Every `gh` call names its repo
  (`--repo`, from the clone's origin) where the origin names one, never the remote `gh` would infer.

- **A moved repo** (§4.4b *What the daily gate sweep does*, TD-3600): `sweep()` files no copy of a question, so
  the board gets nothing but a note's archive and no other repo gets a notices PR. A check that is broken, can no
  longer pass or has waited 30 days, and a lift that could not be written, is one `Kind: build` entry each
  (`ledger.plan_check_build`, its id from the home's counter), all in the day's `sweep/` PR.
- **With several homes on one repo** (§4.4c *A wait each home answers from its own log*, TD-4141) a home that does
  not do the shared work runs `host_log_sweep` in place of all of it: its own reader for each `host-log` gate and the
  lifts of those that passed, on the same road, and nothing else.
- **The record pass** (§4.4 *The same pass records a design's Go*, TD-2222), after the lifts and the board PR:
  every lifted design whose review record is owed the Go (`record_owed`) gets it in one PR on `record/<UTC date>`,
  opened and never merged; nothing while an earlier `record/` PR is open or the day's branch was written, and a
  record a closed record PR names is held for the re-ask window.

`due`, `lifts_branch`, `write_record`, `is_go` and `summary` are pure; the rest shells out and is called in a thread."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Collection, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sessionorc import board as board_mod
from sessionorc import cadence, entryid, gitinfo, reports
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc.ledgerboard import board as lb_board
from sessionorc.ledgerboard import ledger as lb_ledger

log = logging.getLogger("shiftlead.agent")

LEDGER = "docs/ledger"  # a split ledger: the sweep reads no v1 file here
SWEEP_BRANCH = reports.SWEEP_PREFIX  # the board PR's branch: sweep/<UTC date> (`reports.sweep_of`)
LIFTS_BRANCH = reports.LIFTS_PREFIX  # a pass's lifts PR's: lifts/<YYYY-MM-DDTHHMMZ> (`reports.lifts_of`)
# a lifts PR body's line for each lift it holds, which the next pass and the reading read back
LIFT_LINE = reports.LIFT_LINE
SESSION = "gate-sweep"  # the session an item the sweep files names
GIT_TIMEOUT = 60.0
GH_TIMEOUT = 60.0
SCRIPT_TIMEOUT = 600.0  # one pinned script: `event_checks.py`'s forge calls (30 s each), or one `ledger.py lift`
HOSTLOG_TIMEOUT = 120.0  # one `hostlog.py check`: a fixed hard bound over the reader's own (at most 90 s)
LOG_SOURCES = "docs/ledger/log-sources.toml"  # the repo's host-log sources, read where its ledger was


class SweepError(Exception):
    """A step that could not be made: the run's line says why."""


class PushRefused(SweepError):
    """A push origin would not take."""


LIFTS_NAMES = 5  # the branch names, a minute apart, a pass's lifts try where another home holds the first


def by_token(name: str) -> str:
    """A home's name as the lift's Log line writes who lifted: one token of `[A-Za-z0-9_.@/-]`."""
    return re.sub(r"[^A-Za-z0-9_.@/-]", "-", name) or "host"


def due(last: date | None, today_utc: date) -> bool:
    """Whether a repo whose last run was on `last` (None: none since the agent started) is swept today."""
    return last is None or last < today_utc


def lifts_branch(today_utc: date, now: datetime) -> str:
    """A pass's lifts head, `lifts/<YYYY-MM-DDTHHMMZ>` (`reports.lifts_of` reads it back)."""
    return f"{LIFTS_BRANCH}{today_utc.isoformat()}T{now.astimezone(UTC):%H%M}Z"


def eligible(root: Path | str) -> tuple[bool, str | None]:
    """Whether the home sweeps `root`: `(True, None)`, or `(False, why)` — not pinned (agent-cadence's own
    source sweeps by hand), no split ledger, or a pinned tree that cannot be made or holds no script."""
    if not cadence.pinned(root):
        return False, "not pinned"
    if not (Path(root) / LEDGER / "README.md").is_file():
        return False, f"no {LEDGER}/README.md"
    payload, why = cadence.tree(root)
    if payload is None:
        return False, f"pinned, no tree: {why}"
    for script in ("event_checks.py", "ledger.py"):
        if not (payload / "scripts" / script).is_file():
            return False, f"no scripts/{script} in the pinned tree"
    return True, None


# ── reading ───────────────────────────────────────────────────────────────────────────────────


def _git(cwd: Path | str, *args: str, ident: list[str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*gitinfo.GIT, *(ident or []), "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
        check=False,
        stdin=subprocess.DEVNULL,
    )


def _words(cp: subprocess.CompletedProcess[str], what: str) -> str:
    lines = (cp.stderr or cp.stdout or "").strip().splitlines()
    return f"{what}: {lines[-1][:200] if lines else f'exit {cp.returncode}'}"


def _show(root: Path | str, ref: str, path: str) -> str | None:
    cp = _git(root, "show", f"{ref}:{path}")
    return cp.stdout if cp.returncode == 0 else None


def origin_url(root: Path | str) -> str:
    cp = _git(root, "remote", "get-url", "origin")
    return cp.stdout.strip() if cp.returncode == 0 else ""


def board_at(io: ledger_mod.Io) -> lb.Board | None:
    """The board in the tree `io` reads, whole, as ledgerboard's `load_board()` gives it (v3.0, TD-1881; agent-cadence
    `gate_sweep.py`'s `board_at`): at `BOARD_DIR` where the tree holds that directory, else at `BOARD_V2_PATH` (a v2
    board and its archive, or a stub naming the directory); None where it has none."""
    ls, read = io
    path = lb.BOARD_DIR if ls(lb.BOARD_DIR) is not None else lb.BOARD_V2_PATH
    board = lb.load_board(path, ls, read)
    return None if board.form is None else board


def board_of(root: Path | str) -> tuple[str, str, lb.Board] | None:
    """`(origin_url, basename, Board)` of the board at `root`'s `origin/<default>`, read whole through
    `load_board()`, as `sweep()` takes it (v3.0); None where it has no such ref or no board there."""
    ref = ledger_mod.default_ref(root)
    if ref is None:
        return None
    io = ledger_mod.git_io(root, ref, "docs")
    board = board_at(io) if io is not None else None
    if board is None:
        return None
    return origin_url(root), Path(root).name, board


class Tree:
    """A temporary worktree of `root` at `base`, on a new `branch` (None: detached), removed on leaving."""

    def __init__(self, root: Path | str, base: str, branch: str | None = None) -> None:
        self.root, self.base, self.branch = Path(root), base, branch
        self.dir = Path(tempfile.mkdtemp(prefix="ao-gate-sweep-"))
        self.made = False

    def __enter__(self) -> Path:
        if self.branch and _git(self.root, "rev-parse", "--verify", "-q", f"refs/heads/{self.branch}").returncode == 0:
            self.__exit__()
            raise SweepError(f"a local branch {self.branch} exists — someone's work: left alone")
        how = ["-b", self.branch] if self.branch else ["--detach"]
        cp = _git(self.root, "worktree", "add", "-q", *how, str(self.dir), self.base)
        if cp.returncode != 0:
            self.__exit__()
            raise SweepError(_words(cp, "git worktree add"))
        self.made = True
        return self.dir

    def __exit__(self, *_: object) -> None:
        for args in (("worktree", "remove", "--force", str(self.dir)), ("worktree", "prune")):
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                _git(self.root, *args)
        shutil.rmtree(self.dir, ignore_errors=True)
        if self.made and self.branch:  # pushed or not, the branch is the PR's, never a save-point
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                _git(self.root, "branch", "-D", self.branch)


def _script(tree: Path, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    """The pinned agent-cadence's `script`, resolved from `tree`'s own pin, run there."""
    argv, env = cadence.command(tree, "run", script, *args)
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=SCRIPT_TIMEOUT,
        cwd=str(tree),
        env=env,
        stdin=subprocess.DEVNULL,
        check=False,
    )


def checks(tree: Path) -> list[dict[str, Any]]:
    """Each open event gate's check as `event_checks.py --json` answers it in `tree`: `[{id, name, outcome,
    evidence, why}]`. Exit 1 (a check errored) is an answer; anything else that is not the script's JSON
    raises, since no gate may then be read as anything."""
    try:
        cp = _script(tree, "event_checks.py", "--json")
    except subprocess.TimeoutExpired:
        raise SweepError(f"event_checks.py: timed out after {SCRIPT_TIMEOUT:.0f}s") from None
    if cp.returncode not in (0, 1):
        raise SweepError(_words(cp, "event_checks.py"))
    try:
        rows = json.loads(cp.stdout)["checks"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise SweepError(f"event_checks.py: exit {cp.returncode}, output is not its --json") from None
    return [r for r in rows if isinstance(r, dict) and r.get("id") and r.get("name")]


# ── host-log: the home's own reader run (§4.4 *The check*, TD-1388) ──────────────────────────────


def host_log_gates(text: str) -> list[dict[str, Any]]:
    """Every open entry's event gate whose section's check is `host-log`, in ledger order: `{id, name, check,
    since}`, `check` the vendored `parse_check()` reading and `since` the gate's `gate_added()` day (None when it
    gives none). A gate whose section is missing or unreadable is not here: `event_checks.py` reports it."""
    out = []
    for tid, body in lb._entry_texts(text).items():
        found = lb.entries(body)
        if not found or lb.first_word(found[0]["fields"].get("status")) in lb.ARCHIVED_WORDS:
            continue
        secs = lb.event_sections(body)
        for name in dict.fromkeys(lb.parse_gates(found[0]["blocked_raw"])["events"]):
            mine = [x for x in secs if x["name"] == name]
            if len(mine) != 1 or mine[0]["problem"] or (mine[0]["check"] or {}).get("type") != "host-log":
                continue
            added = lb.gate_added(body, f"event ({name})")
            out.append(
                {"id": tid, "name": name, "check": mine[0]["check"], "since": added.isoformat() if added else None}
            )
    return out


def check_line(c: dict[str, Any]) -> str:
    """A `host-log` check as `parse_check()` read it, written back as one argument: `host-log <source> [kind
    <kind>] [times <N>] "<text>"`."""
    words = ["host-log", c["source"]] + (["kind", c["kind"]] if c.get("kind") else [])
    words += ["times", str(c["times"])] if c.get("times", 1) != 1 else []
    return " ".join([*words, f'"{c["text"]}"'])


def forge_visibility(root: Path | str, remote: str) -> str | None:
    """The repo's visibility on its forge, lower case (`private`, `internal`, `public`), or None when it could not
    be read: GitHub's `gh repo view --json visibility` run in `root` (never `isPrivate`, true for an internal repo
    too), GitLab's project `visibility` through `glab api`."""
    kind, where = reports.forge_of(remote)
    try:
        if kind == "gitlab":
            host, _, path = where.partition("/")
            got, why = reports._glab_api(root, host, f"projects/{quote(path, safe='')}", GH_TIMEOUT)
            word = str(got.get("visibility") or "") if isinstance(got, dict) and why is None else ""
        elif kind == "github":
            cp = _gh(root, "repo", "view", "--json", "visibility", "--jq", ".visibility")
            word = cp.stdout.strip() if cp.returncode == 0 else ""
        else:
            word = ""
    except (OSError, subprocess.SubprocessError):
        word = ""
    word = word.lower()
    return word if word in ("private", "internal", "public") else None


def host_log(root: Path | str, gate: dict[str, Any], *, conf: str, host: dict[str, Any]) -> dict[str, Any]:  # noqa: C901 — TD-3728
    """One `host-log` gate's `{outcome, evidence, why}` from agent-cadence's reader, run through `root`'s pin as
    the home runs every agent-cadence word, with `conf` (the repo's `log-sources.toml`) on standard input and
    `host`'s `repo` id, `visibility` and `host_file`. The reader's `none` is outcome None (left out of the sweep's
    results); a non-zero exit, output that is not one JSON object, or no answer in HOSTLOG_TIMEOUT is `error`, as
    is a repo the reader cannot run for: neither pinned nor agent-cadence's source, no `<repo>` id, no tree."""

    def err(why: str) -> dict[str, Any]:
        return {"outcome": "error", "evidence": None, "why": why}

    if not (cadence.pinned(root) or cadence.is_source(root)):
        return err("the repo neither pins agent-cadence nor is its source, so hostlog.py cannot run for it")
    if not host.get("repo"):
        return err("the repo's origin gives no <repo> id")
    payload, why = cadence.tree(root)
    if payload is None:
        return err(f"agent-cadence's pinned tree could not be made: {why}")
    args = ["--repo-config", "-", "--host-config", str(host["host_file"]), "--repo", str(host["repo"])]
    args += ["--visibility", "private" if host.get("visibility") == "private" else "public"]
    args += ["--since", gate["since"]] if gate.get("since") else []
    argv, env = cadence.command(root, "run", "hostlog.py", "check", *args, check_line(gate["check"]))
    try:
        cp = subprocess.run(
            argv,
            input=conf,
            capture_output=True,
            text=True,
            timeout=HOSTLOG_TIMEOUT,
            cwd=str(root),
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return err(f"hostlog.py gave no answer in {HOSTLOG_TIMEOUT:.0f} s")
    except OSError as e:
        return err(f"hostlog.py could not run: {e}")
    try:
        out = json.loads(cp.stdout) if cp.returncode == 0 else None
    except ValueError:
        out = None
    if not isinstance(out, dict) or out.get("outcome") not in (*lb.CHECK_OUTCOMES, "none"):
        return err(f"hostlog.py gave no outcome (exit {cp.returncode}): {(cp.stderr or '').strip()[:200]}")
    problem = out.get("problem")
    if out["outcome"] == "none":
        return {"outcome": None, "evidence": None, "why": problem or "this host serves no such source"}
    if out["outcome"] == "passed":
        return {"outcome": "passed", "evidence": out.get("evidence"), "why": None}
    return {"outcome": out["outcome"], "evidence": None, "why": problem or f"{out.get('count', 0)} counted"}


def host_log_rows(
    root: Path | str, base: str, text: str, rows: list[dict[str, Any]], host: dict[str, Any]
) -> list[dict[str, Any]]:
    """`rows` (`event_checks.py`'s answers) with each `host-log` gate's answer replaced by the home's own,
    one gate at a time, the reader given the repo's `log-sources.toml` from `base` (empty when it has none);
    each answer's `why` (the reader's `problem`) goes to the home's log, never the board."""
    gates = host_log_gates(text)
    if not gates:
        return rows
    mine = {(g["id"], g["name"]) for g in gates}
    out = [r for r in rows if (r.get("id"), r.get("name")) not in mine]
    conf = _show(root, base, LOG_SOURCES) or ""
    for g in gates:
        got = host_log(root, g, conf=conf, host=host)
        if got["why"]:
            log.info("%s: %s event (%s), host-log %s — %s", root, g["id"], g["name"], got["outcome"], got["why"])
        out.append({"id": g["id"], "name": g["name"], **got})
    return out


def _ledger_at(root: Path | str, base: str | None = None) -> tuple[str, str, str | None]:
    """`(base, text, archive)` of the ledger at `base` (`origin/<default>`); SweepError where it cannot be read."""
    base = base or ledger_mod.default_ref(root)
    if base is None:
        raise SweepError("no origin/<default>")
    io = ledger_mod.git_io(root, base, "docs")
    if io is None:
        raise SweepError(f"{base}'s tree could not be listed")
    _, text, archive, faults = ledger_mod.read_pair(LEDGER, io)
    if text is None:
        raise SweepError(ledger_mod.fault_words(LEDGER, faults) if faults else f"no {LEDGER} on {base}")
    return base, text, archive


def plan(
    root: Path | str,
    others: list[Path | str],
    *,
    today_utc: date,
    today_local: date,
    host: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The sweep's plan for the repo at `root`: `sweep()`'s `{to_file, to_close, lifts}` with `repo`, `base`,
    `boards` (each board read, by its sweep name) and `checks`. With `host` (`{repo, visibility, host_file}`,
    the home's) each `host-log` gate is answered by the home's own reader run (`host_log_rows`). Another repo's
    id in an entry's Blocked by is resolved over `root` and `others` (`ledger.Registry`), so a decision waiting
    on open work there is deferred. Raises SweepError when it cannot be made."""
    base, text, archive = _ledger_at(root)
    moved = ledger_mod.is_moved(text)
    own = board_of(root)
    if own is None and not moved:  # a moved repo may keep no board (§4.4b *The board keeps notes*)
        raise SweepError(
            f"no board at {lb.BOARD_DIR}/ or {lb.BOARD_V2_PATH} on {base}: the sweep's event items go on this repo's "
            "own board"
        )
    url = own[0] if own else origin_url(root)
    repo = lb.origin_path(url) or Path(root).name
    boards, seen = [own] if own else [], {lb.origin_key(url) or str(Path(root).resolve())}
    roots: dict[str, str] = {}  # each other board's clone, by the name sweep() files it under
    for other in others:
        key = lb.origin_key(origin_url(other)) or str(Path(other).resolve())
        if key in seen:
            continue  # another worktree or clone of a repo already read
        if (b := board_of(other)) is not None:
            seen.add(key)
            boards.append(b)
            roots.setdefault(lb.origin_key(b[0]) or b[1], str(other))
    with Tree(root, base) as tree:
        rows = checks(tree)
    if host is not None:
        rows = host_log_rows(root, base, text, rows, host)
    results = {(r["id"], r["name"]): (r.get("outcome"), r.get("evidence")) for r in rows if r.get("outcome")}
    # The resolver the home passes pickable(): a decision whose entry waits on another repo's open entry
    # (`<repo>#TD-n`) is deferred, not asked (ledgerboard v3.5, TD-150; TD-1977).
    resolve = ledger_mod.Registry([str(root), *(str(o) for o in others)])
    try:
        out = lb.sweep([text, archive or ""], boards, results, today_utc, today_local, repo=repo, resolve=resolve)
    except lb.Refused as e:
        raise SweepError(f"sweep() refused: {e}") from None
    own_key = lb.origin_key(url) or Path(root).name
    _same_questions(out["to_file"].get(own_key) or [], text)
    return {
        "repo": repo,
        "base": base,
        "own": own_key,
        "boards": [lb.origin_key(b[0]) or b[1] for b in boards],
        "roots": roots,
        "checks": rows,
        "moved": moved,
        "builds": [],
        **out,
    }


_DECISION_CTX = re.compile(rf"({entryid.ID}) decision \([^)]+\)")


def _same_questions(items: list[dict[str, Any]], text: str) -> None:
    """**The same question asked again** (design §4.9c *What the item holds*, TD-3412): each decision item `sweep()`
    files on this repo's board for an entry whose Log's last `asked by the stage record:` mark ends with the digest of
    the Ask and Answers the entry holds now has its Recommended line written in the design's two forms, from the
    entry's marked answer, in place of the sweep's list of the answers that lift, and its context nested as the first
    asking's was, from the entry's Context section (TD-3484). Any other keeps the sweep's."""
    texts: dict[str, str] | None = None
    for it in items:
        m = _DECISION_CTX.fullmatch(str(it.get("context") or ""))
        if it.get("kind") != "decide" or not m or not isinstance(it.get("detail"), dict):
            continue
        if texts is None:
            texts = {e["id"]: body for e, body in _entry_texts(text)}
        body = texts.get(m.group(1), "")
        got = board_mod.reasked(body)
        if got is not None:
            context = board_mod.asked_context(body) or it["detail"]["context"]
            it["default"], it["detail"] = got[0], {**it["detail"], "context": context, "recommended": got[1]}


# ── writing ───────────────────────────────────────────────────────────────────────────────────


def gh_repo(root: Path | str) -> str | None:
    """`root`'s repo as `gh` names it, `<host>/<owner>/<repo>` from its origin; None for an origin that names
    none (a local path), where `gh` infers it from the directory as before."""
    return lb.origin_key(origin_url(root))


def _gh(root: Path | str, *args: str) -> subprocess.CompletedProcess[str]:
    """`gh` in `root`, aimed at `root`'s origin by `--repo` (`repo view`: its argument) rather than whatever
    remote `gh` would infer, which may be an upstream. An origin that names no repo (a local path) has no forge
    repo to name, and `gh` infers there as before."""
    if (slug := gh_repo(root)) is not None:
        args = (*args[:2], slug, *args[2:]) if args[:2] == ("repo", "view") else (*args, "--repo", slug)
    return subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        timeout=GH_TIMEOUT,
        cwd=str(root),
        check=False,
        stdin=subprocess.DEVNULL,
    )


def prs(root: Path | str, *narrow: str, state: str = "all", extra: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """The repo's pull requests in `state` (`all` or `open`), as `[{number, state (open|merged|closed), head,
    files}]` and each of `extra`'s fields (a string, empty when the forge gave none): the newest 300, or with
    `narrow` (`--head <branch>`, `--search <q>`) those it matches. A one-open rule reads `open`, so an open PR
    older than the newest 300 of every state still counts."""
    fields = ",".join(["number", "state", "headRefName", "files", *extra])
    cp = _gh(root, "pr", "list", "--state", state, "--limit", "300", *narrow, "--json", fields)
    if cp.returncode != 0:
        raise SweepError(_words(cp, "gh pr list"))
    try:
        rows = json.loads(cp.stdout or "[]")
    except json.JSONDecodeError:
        raise SweepError("gh pr list: output is not JSON") from None
    return [
        {
            "number": int(r["number"]),
            "state": str(r.get("state") or "").lower(),
            "head": str(r.get("headRefName") or ""),
            "files": [str(f.get("path") or "") for f in r.get("files") or [] if isinstance(f, dict)],
            **{k: str(r.get(k) or "") for k in extra},
        }
        for r in rows
        if isinstance(r, dict) and "number" in r
    ]


def _ship(  # noqa: C901 — TD-3728
    root: Path | str,
    tree: Path,
    branch: str,
    base: str,
    subject: str,
    body: str,
    committed: Callable[[str, str], None] | None = None,
    others: tuple[str, ...] = (),
    given_up: Callable[[str], None] | None = None,
) -> str:
    """Commit everything in `tree`, push `branch`, open its PR against `base`; the PR's URL. A push is never
    forced, and a PR the forge would not open has its pushed branch deleted again. `committed` is handed the
    commit's sha and the branch before its push, and a raise from it pushes nothing. Where origin holds the name
    (another home's write at the same moment, §4.4c), the next of `others` is taken, `given_up` told of each left."""
    ident = []
    for key in ("user.name", "user.email"):
        if v := _git(root, "config", key).stdout.strip():
            ident += ["-c", f"{key}={v}"]
    for args in (("add", "-A"), ("commit", "-q", "-m", subject)):
        cp = _git(tree, *args, ident=ident)
        if cp.returncode != 0:
            raise SweepError(_words(cp, f"git {args[0]}"))
    head = _git(tree, "rev-parse", "HEAD")
    if head.returncode != 0:
        raise SweepError(_words(head, "git rev-parse"))
    names = [branch, *others]
    while True:
        branch = names.pop(0)
        if committed is not None:
            committed(head.stdout.strip(), branch)
        cp = _git(tree, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        if cp.returncode == 0:
            break
        refused = PushRefused(_words(cp, f"git push {branch}") + f" — if origin holds {branch} with no PR, delete it")
        if not (names and _remote_has(root, branch)):
            raise refused
        if given_up is not None:
            given_up(branch)
    cp = _gh(tree, "pr", "create", "--base", base, "--head", branch, "--title", subject, "--body", body)
    if cp.returncode != 0:
        gone = _git(tree, "push", "-q", "origin", "--delete", branch).returncode == 0
        raise SweepError(_words(cp, "gh pr create") + (f"; {branch} deleted again" if gone else f"; {branch} left"))
    return (cp.stdout.strip().splitlines() or [""])[-1]


def _swept_about(root: Path | str, ctx: str) -> bool:
    """Whether a `sweep/` PR open or merged names `Context: <ctx>` in its body — an item filed since the
    clone last fetched (gate_sweep.py's `prs_naming` rule)."""
    hits = prs(root, "--search", f'"Context: {ctx}" in:body')
    return any(reports.sweep_of(q["head"]) == "sweep" and q["state"] in ("open", "merged") for q in hits)


def _contexts(board: lb.Board) -> set[str]:
    """Every item's `Context:` on the board, open or closed (the board read whole), folded as `gate_sweep.py` does."""
    return {" ".join(it.context.split()).rstrip(".").lower() for it in [*board.items, *board.closed] if it.context}


def open_rows(root: Path | str) -> list[dict[str, Any]]:
    """The repo's open pull requests with what says whose each is and what it lifts: `[{number, head, files,
    body, author, fork}]`, from one `gh pr list`."""
    fields = "number,headRefName,files,body,author,isCrossRepository"
    cp = _gh(root, "pr", "list", "--state", "open", "--limit", "300", "--json", fields)
    if cp.returncode != 0:
        raise SweepError(_words(cp, "gh pr list"))
    try:
        rows = json.loads(cp.stdout or "[]")
    except json.JSONDecodeError:
        raise SweepError("gh pr list: output is not JSON") from None
    return [
        {
            "number": int(r["number"]),
            "head": str(r.get("headRefName") or ""),
            "files": [str(f.get("path") or "") for f in r.get("files") or [] if isinstance(f, dict)],
            "body": str(r.get("body") or ""),
            "author": str((r.get("author") or {}).get("login") or ""),
            "fork": bool(r.get("isCrossRepository")),
        }
        for r in rows
        if isinstance(r, dict) and "number" in r
    ]


def held_by_open(
    root: Path | str, lifts: list[dict[str, Any]], opened: list[dict[str, Any]], login: str | None,
    handed: Collection[int],
) -> dict[tuple[str, str], int]:  # fmt: skip
    """Which of `lifts` an open pull request of the org's own already holds, `{(id, gate): its number}` (§4.4 *A pass
    that finds one open leaves it alone*): every gate a `lifts/` one's `- lift:` lines name, one a session took out
    of it since among them, and a gate another open PR's diff lifts. A fork's, or another login's not handed over,
    holds nothing; while the home's login is unread a branch of this repo counts for this pass and a fork's never
    does."""
    mine = [q for q in opened if reports.outside(q, login, handed) in (None, reports.LOGIN_UNREAD)]
    out: dict[tuple[str, str], int] = {}
    for q in mine:
        if reports.lifts_of(q["head"]):
            for m in LIFT_LINE.finditer(q["body"]):
                out.setdefault((m[1], m[2]), q["number"])
    diffs: dict[int, str | None] = {}
    for x in lifts:
        key = (x["id"], x["gate"])
        if key in out:
            continue
        path = f"{LEDGER}/{x['id']}.md"
        for q in mine:
            if path not in q["files"]:
                continue
            n = q["number"]
            if n not in diffs:
                cp = _gh(root, "pr", "diff", str(n))
                diffs[n] = cp.stdout if cp.returncode == 0 else None
            if diffs[n] and re.search(rf"^\+.*gate lifted: {re.escape(x['gate'])} ", diffs[n] or "", re.M):
                out[key] = n
                break
    return out


def ledger_errors(tree: Path, since: str) -> dict[tuple[str, ...], str]:
    """The errors the pinned `ledger.py --check --since <since>` gives in `tree`, the form the merge check's ledger
    row fails on, `{key: words}`, `cross-repo` ones aside, which that row only notes. SweepError when the check
    cannot run, which is never *no errors*."""
    args = ["--check", "--since", since, "--ledger", str(tree / LEDGER), "--json"]
    try:
        cp = _script(tree, "ledger.py", *args)
    except subprocess.TimeoutExpired:
        raise SweepError(f"ledger.py --check: timed out after {SCRIPT_TIMEOUT:.0f}s") from None
    if cp.returncode not in (0, 1):
        raise SweepError(_words(cp, "ledger.py --check"))
    try:
        flags = json.loads(cp.stdout)["flags"]
        return {
            (str(f.get("id")), str(f.get("field")), str(f.get("kind")), str(f.get("text"))): str(f.get("text"))
            for f in flags
            if f.get("level") == "error" and f.get("kind") != "cross-repo"
        }
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        raise SweepError(f"ledger.py --check: exit {cp.returncode}, output is not its --json") from None


def _write_lift(tree: Path, x: dict[str, Any], by: str) -> None:
    """One lift written into `tree` by the pinned `ledger.py lift`; SweepError with the refusal's words."""
    args = ["lift", x["id"], "--gate", x["gate"], "--by", by, "--ledger", str(tree / LEDGER)]
    if x.get("kind") == "event" and x.get("evidence"):
        args += ["--evidence", str(x["evidence"])]
    cp = _script(tree, "ledger.py", *args)
    if cp.returncode != 0:
        raise SweepError(_words(cp, "ledger.py lift"))


def _lift_why(x: dict[str, Any]) -> str:
    """The evidence a `- lift:` line ends on: *date reached*, or the event check's evidence, on one line."""
    return "date reached" if x.get("kind") == "until" else " ".join(str(x.get("evidence") or "").split())


def write_lifts(  # noqa: C901 — TD-3728
    root: Path | str,
    base: str,
    lifts: list[dict[str, Any]],
    by: str,
    *,
    today_utc: date,
    now: datetime,
    save: Callable[[str, dict[str, Any] | None], None] | None = None,
    failed: list[tuple[dict[str, Any], str]] | None = None,
) -> tuple[list[str], list[tuple[dict[str, Any], str]]]:
    """Every one of `lifts` that can be written, in one tree and one commit on one `lifts/` head, opened as one
    PR (§4.4 *One bad lift does not hold the others*): each written in turn, then the tree read by `ledger_errors`
    against the commit it was made at, and taken back out where the writer refused it, the check gave an error it
    did not give before it, or the check could not run. `save` is handed the head's entry before the push, and None
    for a name the push then gave up. The run's lines, and each lift left out with why, which is added to `failed` as it
    happens, so a caller keeps them when a later step raises."""
    said: list[str] = []
    failed = [] if failed is None else failed
    branch = lifts_branch(today_utc, now)
    with Tree(root, base, branch) as tree:
        at = _git(tree, "rev-parse", "HEAD")
        if at.returncode != 0:
            raise SweepError(_words(at, "git rev-parse"))
        since = at.stdout.strip()
        good: list[dict[str, Any]] = []
        before: dict[tuple[str, ...], str] | None = None
        for x in lifts:
            try:
                if before is None:
                    before = ledger_errors(tree, since)
                _write_lift(tree, x, by)
                after = ledger_errors(tree, since)
                if new := [w for k, w in after.items() if k not in before]:
                    raise SweepError(new[0])
                cp = _git(tree, "add", "-A")
                if cp.returncode != 0:
                    raise SweepError(_words(cp, "git add"))
            except (SweepError, OSError, subprocess.SubprocessError) as e:
                why = " ".join(str(e).split())
                failed.append((x, why))
                said.append(f"lift {x['id']} {x['gate']}: not written — {why}")
                for args in (("checkout", "-q", "--", "."), ("clean", "-qfd", "--", LEDGER)):
                    cp = _git(tree, *args)
                    if cp.returncode != 0:  # a tree that cannot be put back holds nothing more
                        raise SweepError(_words(cp, f"git {args[0]}")) from None
                continue
            before = after
            good.append(x)
        if not good:
            return said, failed

        def committed(head: str, name: str) -> None:
            if save is not None:
                entry = {"head": head, "at": now.astimezone(UTC).isoformat(), "verdict": "", "why": "", "tries": 0}
                save(name, entry)

        def given_up(name: str) -> None:
            if save is not None:
                save(name, None)

        body = "\n".join(
            [
                "The home's gate sweep (design §4.4 *The sweep's lifts land together*, TD-3509) lifts these gates. "
                "The home merges it once its precheck is green and the merge check passes it.",
                "",
                *[f"- lift: {x['id']} {x['gate']} — {_lift_why(x)}" for x in good],
            ]
        )
        others = tuple(lifts_branch(today_utc, now + timedelta(minutes=n)) for n in range(1, LIFTS_NAMES))
        url = _ship(
            root,
            tree,
            branch,
            base.removeprefix("origin/"),
            lb.sweep_subject(today_utc, len(good)),
            body,
            committed,
            others,
            given_up,
        )
    said.append(f"lifts: opened {url} — {', '.join(x['id'] + ' ' + x['gate'] for x in good)}")
    return said, failed


def _writable(path: str, name: str) -> None:
    """SweepError naming `name`'s split where the board at `path` cannot take a v3.0 write (a v2 board: the writers
    refuse it), else nothing — what a sweep skips is said, never a silent no-op (agent-cadence `gate_sweep.py`)."""
    why = lb_board.v3_problem(lb_board._load(path))
    if why:
        raise SweepError(
            f"{name}'s board cannot be written: {why}"
            + (f" — {name} splits its board first, in its own v3.0 bump" if "v2" in why else "")
        )


def _write_board(
    path: str, items: list[dict], ids: list[str], today_local: date, by: str, why: str, *, name: str = "the repo"
) -> int:
    """File `items` on, and close the open items whose ids are `ids` on, the v3 board at `path` (the stub, which
    names the directory) through the vendored writer, each item due today under the session `SESSION`; how many it
    closed. A v2 board is refused before anything is written (`_writable`)."""
    _writable(path, name)  # the repo's name: `path` is in a tree of the sweep's own
    for it in items:
        lb_board.apply(
            lb_board.plan_add(
                path,
                it["text"],
                due=today_local.isoformat(),
                context=it["context"],
                kind=it["kind"],
                answers=it["answers"],
                default=it["default"],
                detail=it["detail"],
                lifts=it["lifts"],
                session=SESSION,
                host=by,
                today=today_local,
                tool="gate-sweep",
            )
        )
    open_ = {it.id for it in lb_board.load_v3(path).items}
    closed = 0
    for item in [i for i in ids if i in open_]:  # by id: no close moves another item (v3.0)
        lb_board.apply(lb_board.plan_edit(path, "done", item, today=today_local, why=why, tool="gate-sweep"))
        closed += 1
    return closed


# `reserve(count)`: that many ids from the home's counter, `[(id, its take's nonce or None)]`
Reserve = Callable[[int], list[tuple[str, str | None]]]


def _buildable(led: lb_ledger.Ledger, b: dict[str, Any]) -> bool:
    """Whether an entry is filed about the gate `b` names: not while one filed about it is still open, nor while the
    waiting entry is with the person or no longer carries the gate (`plan_check_build` refuses both, and no id is
    spent on a refusal)."""
    try:
        path, archived = led.entry_file(b["id"])
    except lb.Refused:
        return False
    text, arch = led.texts()
    entry = led.files[path]
    gates = lb.parse_gates(lb.entries(entry)[0]["blocked_raw"], moved=True)
    return (
        not archived
        and not (gates["decisions"] or gates["steps"])
        and b["gate"].lower() in {g.lower() for g in lb.gate_items(gates)}
        and lb.open_check_entry((text, arch), entry, b["gate"]) is None
    )


def _write_builds(
    root: Path | str, tree: Path, builds: list[dict[str, Any]], reserve: Reserve | None, by: str, today_utc: date
) -> tuple[list[str], list[str]]:
    """One `Kind: build` entry for each of `builds` written into `tree` (§4.4b *What the daily gate sweep does*):
    the lines of what was filed, and of what was not."""
    filed: list[str] = []
    said: list[str] = []
    try:
        led = lb_ledger.Ledger.open(str(tree / LEDGER))
        wanted = [b for b in builds if _buildable(led, b)]
    except (lb.Refused, OSError, ValueError) as e:
        raise SweepError(f"the ledger could not be read: {e}") from None
    if not wanted:
        return filed, said
    if reserve is None:
        return filed, [f"build: {len(wanted)} entries not filed — no id counter to take their numbers from"]
    takes = reserve(len(wanted))
    resolve = ledger_mod.Registry([str(root)])
    for b, (tid, take) in zip(wanted, takes, strict=True):
        try:
            led = lb_ledger.Ledger.open(str(tree / LEDGER))  # with the entries already written
            with lb_ledger.prefixed(lb_ledger._names(led)):
                plan = lb_ledger.plan_check_build(
                    led, b["id"], b["gate"], b["wrong"], by, tid, take=take, evidence=b.get("evidence"),
                    resolve=resolve, today=today_utc.isoformat(),
                )  # fmt: skip
            lb_ledger.apply(plan)
        except (lb.Refused, lb_ledger.Unusable, OSError, ValueError) as e:
            said.append(f"build: {b['id']} {b['gate']}: not filed — {e}")
            continue
        filed.append(f"{plan.info['id']} (about {b['id']} {b['gate']}: {b['wrong']})")
    return filed, said


def _own_board(
    root: Path | str,
    p: dict[str, Any],
    items: list[dict],
    keys: list[str],
    today_utc: date,
    today_local: date,
    by: str,
    builds: list[dict[str, Any]] | None = None,
    reserve: Reserve | None = None,
) -> str:
    """This repo's `sweep/` PR: its board items and closes, and a moved repo's build entries."""
    builds = builds or []
    earlier = [q for q in prs(root, state="open") if reports.sweep_of(q["head"]) == "sweep"]
    if earlier:
        waits = f"{len(items)} to file, {len(keys)} to close"
        if builds:
            waits += f", {len(builds)} entries to file"
        return f"board: an earlier sweep PR #{earlier[0]['number']} is open — {waits} wait for it"
    branch = f"{SWEEP_BRANCH}{today_utc.isoformat()}"
    with Tree(root, p["base"], branch) as tree:
        closed = 0
        if items or keys:
            board = str(tree / lb.BOARD_V2_PATH)  # the stub names the directory; a v2 board is refused (split first)
            # a moved repo's sweep closes only old notes, which have no condition (§4.4b *The board keeps notes*)
            why = "a note 30 days old is archived" if p.get("moved") else "its condition no longer holds"
            closed = _write_board(board, items, keys, today_local, by, f"the gate sweep: {why}", name=Path(root).name)
        filed, said = _write_builds(root, tree, builds, reserve, by, today_utc)
        if not (items or closed or filed):
            return "; ".join(said) or "board: nothing to file"
        # no ledger id: TD-1376 is shiftlead's, and another repo's merge gate refuses a title naming it (TD-2022)
        kind = "ledger" if filed else "board"
        subject = f"{kind}: gate sweep {today_utc.isoformat()} — {len(items) + len(filed)} filed, {closed} closed"
        body = "\n".join(
            ["The home's gate sweep (design §4.4, TD-1376) on this repo's own board and ledger.", ""]
            + [f"- file: [{it['kind']}] {it['text']} — Context: {it['context']}" for it in items]
            + [f"- file: {line}" for line in filed]
            + [f"- close: {k}" for k in keys]
            + ["", "Review it like any PR (cadence §4)."]
        )
        url = _ship(root, tree, branch, p["base"].removeprefix("origin/"), subject, body)
    return "; ".join([f"board: opened {url}", *said])


NOTICES_BRANCH = reports.NOTICES_PREFIX  # a PR on another repo's board: notices/<this repo>-sweep-<UTC date>
# a repo's visibility on its forge, least visible first: an item never goes to a board more visible than its words' repo
VISIBILITY = {"PRIVATE": 0, "INTERNAL": 1, "PUBLIC": 2}


def visibility(root: Path | str) -> str:
    """The repo's visibility on its forge (`forge_visibility`: `gh repo view`, or GitLab's through `glab api`),
    `PRIVATE`, `INTERNAL` or `PUBLIC`; SweepError when it cannot be read — an unread visibility writes nothing."""
    got = forge_visibility(root, origin_url(root))
    if got is None:
        raise SweepError(f"{Path(root).name}: its visibility on its forge could not be read")
    return got.upper()


# A code span (left as it is: an `@name` inside one notifies nobody) is a run of backticks closed by the next run of
# the same length (CommonMark), kept whole; else an `@name` or `@org/team` outside one. A run with no such partner
# is plain text: it is escaped, so it can never pair with a span put round a name after it and leave that name
# bare (TD-3078); a backtick escaped already is kept as it is, and so is an escaped backslash, so the backtick after
# one is read as the real one it is. A wrap that would touch a span's backticks (`` ``x``@a `` or `` @a``x`` ``) is
# kept apart from them by an empty HTML comment, which renders as nothing: run together they would be one longer
# run, and the wrap's last backtick would be left to pair with a later span (review of #6177).
MENTION = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)|\\[\\`]|(`+)|(?<!\w)@([A-Za-z0-9][\w-]*(?:/[\w.-]+)?)", re.S)


APART = "<!-- -->"  # between a wrap and a span's backticks: renders as nothing, and keeps the two runs apart


def unmention(text: str) -> str:
    """`text` with each `@name` (and `@org/team`) outside a code span put in one, so a PR body copying it notifies
    nobody; a span already there is left as it is, and a backtick run with no closing partner is escaped, which
    renders it as the same plain text. A wrap straight after a span's closer, or straight before its opener, is kept
    apart from it by `APART`."""
    text = str(text)
    span_end = -1  # where the last span matched ended

    def one(m: re.Match[str]) -> str:
        nonlocal span_end
        if m.group(3):
            nxt = MENTION.match(text, m.end())
            before = APART if m.start() == span_end else ""
            after = APART if nxt is not None and nxt.group(1) else ""
            return f"{before}`@{m.group(3)}`{after}"
        if m.group(1):
            span_end = m.end()
        if m.group(2):
            return "\\`" * len(m.group(2))
        return m.group(0)

    return MENTION.sub(one, text)


def _held_by_notices(there: Path | str, mark: re.Pattern[str], ctx: str, today_utc: date) -> int | None:
    """The number of a notices PR from this repo (its branch matching `mark`) merged or closed within the re-ask window
    (`lb.SWEEP_REASK_DAYS`) whose body files an item with `Context: <ctx>`, else None: a closed one is the
    person's no for that window, and a merged one the clone has not fetched yet would file the item twice. A
    PR whose date the forge did not give holds it too."""
    line = re.compile(rf"— Context: {re.escape(ctx)}$", re.M)
    for q in prs(there, "--search", f'"Context: {ctx}" in:body', extra=("body", "closedAt", "mergedAt")):
        if not mark.match(q["head"]) or q["state"] not in ("merged", "closed") or not line.search(q["body"]):
            continue
        when = q["mergedAt"] or q["closedAt"]
        try:
            day = date.fromisoformat(when[:10]) if when else None
        except ValueError:
            day = None
        if day is None or (today_utc - day).days <= lb.SWEEP_REASK_DAYS:
            return q["number"]
    return None


def _qualify(repo: str, it: dict[str, Any]) -> dict[str, Any]:
    """The item with a bare `TD-n` in its words and detail written `<repo>#TD-n`, the id its `Context:` names:
    on another repo's board a bare id is that repo's own (gate_sweep.py's rule). An id inside a path or a longer
    name (`docs/plans/TD-109-x.md`, `TD-109.md`) is left as written (TD-1868)."""
    m = re.match(rf"\S+#({entryid.ID})\b", str(it.get("context") or ""))
    if not m:
        return it
    bare = re.compile(rf"(?<![#\w/.-]){re.escape(m.group(1))}(?![\w/-]|\.\w)")

    def fix(x: str) -> str:
        return bare.sub(f"{repo.lower()}#{m.group(1)}", x)

    detail = it.get("detail")
    if isinstance(detail, dict):
        detail = {k: [fix(x) for x in v] if isinstance(v, list) else fix(v) for k, v in detail.items()}
    return {**it, "text": fix(str(it["text"])), "detail": detail or None}


def _other_board(
    root: Path | str,
    p: dict[str, Any],
    board: str,
    there: str | None,
    items: list[dict],
    keys: list[str],
    today_utc: date,
    today_local: date,
    by: str,
) -> str:
    """File `items` on, and close `keys` on, another registered repo's `board` by one PR in that repo, as the
    pinned `gate_sweep.py` does (cadence §2.14, TD-229): a temporary worktree of its clone `there` at its
    `origin/<default>`, the branch `notices/<this repo>-sweep-<UTC date>`, opened on its forge and merged by none.
    Nothing while an earlier such PR from this repo is open there, and nothing on a board more visible than this
    repo, since its items carry this repo's entries' words. One line: what was done."""
    n = f"{len(items)} to file, {len(keys)} to close"
    if not there:
        return f"board {board}: not done — no registered clone of it ({n})"
    mine, theirs = visibility(root), visibility(there)
    if VISIBILITY[theirs] > VISIBILITY[mine]:
        return (
            f"board {board}: not written — it is {theirs.lower()}, more visible than this repo ({mine.lower()}), "
            f"and its items carry this repo's entries' words ({n})"
        )
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", p["repo"]).strip("-")
    prefix = f"{NOTICES_BRANCH}{slug}-sweep-"
    mark = re.compile(rf"{re.escape(prefix)}\d{{4}}-\d\d-\d\d$")  # never a notices branch of a repo named <x>-sweep
    earlier = [q for q in prs(there, state="open") if mark.match(q["head"])]
    if earlier:
        return f"board {board}: an earlier sweep PR #{earlier[0]['number']} from this repo is open there — {n} wait"
    held = {}
    for it in items:
        if (num := _held_by_notices(there, mark, str(it["context"]), today_utc)) is not None:
            held[str(it["context"])] = num
    if held:
        items = [it for it in items if str(it["context"]) not in held]
        heard = "; ".join(f"{c} by #{num}" for c, num in held.items())
        if not items and not keys:
            return f"board {board}: nothing to file — held by a notices PR merged or closed there: {heard}"
        n = f"{len(items)} to file, {len(keys)} to close; held by a notices PR merged or closed there: {heard}"
    base = ledger_mod.default_ref(there)
    if base is None:
        return f"board {board}: not done — its clone has no origin/<default> ({n})"
    branch = f"{prefix}{today_utc.isoformat()}"
    with Tree(there, base, branch) as tree:
        path = str(tree / lb.BOARD_V2_PATH)  # the stub names the directory; a v2 board is refused (split first)
        closed = _write_board(path, [_qualify(p["repo"], it) for it in items], keys, today_local, by,
                              f"the gate sweep of {p['repo']}: its condition no longer holds", name=board)  # fmt: skip
        subject = f"board: {p['repo']}'s gate sweep {today_utc.isoformat()} — {len(items)} filed, {closed} closed"
        body = "\n".join(
            [
                f"The home's gate sweep of {p['repo']} (design §4.4, TD-1376) found items that belong on this "
                "repo's board, whose `People:` names the person.",
                "",
            ]
            + [f"- file: [{it['kind']}] {unmention(it['text'])} — Context: {unmention(it['context'])}" for it in items]
            + [f"- close: {unmention(k)}" for k in keys]
            + ["", "Review it like any PR (cadence §4)."]
        )
        url = _ship(there, tree, branch, base.removeprefix("origin/"), subject, body)
    return f"board {board}: opened {url}"


def apply(
    root: Path | str,
    p: dict[str, Any],
    *,
    today_utc: date,
    today_local: date,
    by: str,
    login: str | None = None,
    handed: Collection[int] = (),
    save: Callable[[str, dict[str, Any] | None], None] | None = None,
    now: datetime | None = None,
    reserve: Reserve | None = None,
) -> list[str]:
    """Make the plan's writes: the lifts one PR, this repo's board items and closes one sweep PR, then each
    other registered repo's board one notices PR there. One line each of what was done or skipped; a step that
    fails stops only itself. `login` and `handed` say whose an open PR is, `save` keeps the lifts PR's entry."""
    said: list[str] = []
    items, keys = list(p["to_file"].get(p["own"], [])), list(p["to_close"].get(p["own"], []))
    if p["lifts"] or items or keys or p.get("builds"):
        said += _apply_own(root, p, items, keys, today_utc, today_local, by, login, handed, save, now, reserve)
    for board in sorted({*p["to_file"], *p["to_close"]} - {p["own"]}):
        got, ks = list(p["to_file"].get(board, [])), list(p["to_close"].get(board, []))
        if got or ks:
            there = (p.get("roots") or {}).get(board)
            try:
                said.append(_other_board(root, p, board, there, got, ks, today_utc, today_local, by))
            except Exception as e:  # noqa: BLE001 — one board's failure never stops another's
                said.append(f"board {board}: not done — {e}")
    return said


def _land_lifts(
    root: Path | str,
    base: str,
    lifts: list[dict[str, Any]],
    by: str,
    *,
    today_utc: date,
    login: str | None,
    handed: Collection[int],
    save: Callable[[str, dict[str, Any] | None], None] | None,
    now: datetime | None,
) -> tuple[list[str], list[tuple[dict[str, Any], str]], bool]:
    """The lifts no open pull request holds, written in one (`write_lifts`): the run's lines, each the writer left
    out, and whether the run got to its end. A step that fails is a line, and the next day's pass tries again."""
    said: list[str] = []
    failed: list[tuple[dict[str, Any], str]] = []
    try:
        held = held_by_open(root, lifts, open_rows(root), login, handed)
        said += [f"lift {tid} {gate}: PR #{n} holds it — nothing to do" for (tid, gate), n in held.items()]
        if due_ := [x for x in lifts if (x["id"], x["gate"]) not in held]:
            got, _ = write_lifts(
                root, base, due_, by, today_utc=today_utc, now=now or datetime.now(UTC), save=save, failed=failed
            )
            said += got
    except (SweepError, lb.Refused, OSError, subprocess.SubprocessError) as e:
        said.append(f"lifts: not done — {e}")
        return said, failed, False
    return said, failed, True


def _apply_own(
    root: Path | str,
    p: dict[str, Any],
    items: list[dict],
    keys: list[str],
    today_utc: date,
    today_local: date,
    by: str,
    login: str | None,
    handed: Collection[int],
    save: Callable[[str, dict[str, Any] | None], None] | None,
    now: datetime | None,
    reserve: Reserve | None = None,
) -> list[str]:
    """The lifts and this repo's own board and, in a moved repo, the build entries (`apply`)."""
    said: list[str] = []
    extra: list[dict] = []
    failed: list[tuple[dict[str, Any], str]] = []
    if p["lifts"]:
        got, failed, _ = _land_lifts(
            root, p["base"], p["lifts"], by, today_utc=today_utc, login=login, handed=handed, save=save, now=now
        )
        said += got
    builds = list(p.get("builds") or [])
    if failed and p.get("moved"):  # work for a session, not a question (§4.4b)
        for x, why in failed:
            builds.append({"id": x["id"], "gate": x["gate"], "wrong": "unwritten", "evidence": why[:200]})
    elif failed:
        own = board_of(root)
        asked = _contexts(own[2]) if own else set()
        for x, why in failed:
            ctx = f"{x['id']} {x['gate']} lift"
            try:
                if ctx.lower() in asked or _swept_about(root, ctx):
                    continue
            except (SweepError, OSError, subprocess.SubprocessError) as e:
                said.append(f"lift {x['id']} {x['gate']}: not asked about — {e}")
                continue
            extra.append(
                {
                    "text": f"Lift of {x['gate']} on {x['id']} could not be written: {why[:200]}",
                    "context": ctx,
                    "kind": "act",
                    "answers": None,
                    "default": None,
                    "detail": None,
                    "lifts": None,
                }
            )
    if items or keys or extra or builds:
        try:
            said.append(_own_board(root, p, items + extra, keys, today_utc, today_local, by, builds, reserve))
        except (SweepError, lb.Refused, OSError, subprocess.SubprocessError) as e:
            said.append(f"board: not done — {e}")
    return said


# ── the record pass (§4.4 *The same pass records a design's Go*, TD-2222) ─────────────────────────────────

RECORD_BRANCH = reports.RECORD_PREFIX  # the record PR's branch: record/<UTC date> (`reports.sweep_of`)
REVIEWS = "docs/reviews"  # a design's review record, docs/reviews/TD-<n>.md (cadence §4.8)
GO_ANSWERS = ("go", "go ahead", "yes")  # the answers the presses that give a design its Go log, case-folded
DECISION_LINES = ("gate-added", "gate-lifted", "gate-reassigned", "kept-waiting")  # about the decision gate
DATE_HEAD = re.compile(r"\d{4}-\d{2}-\d{2}")  # `review_stats.py`'s `DATE_RE`, read at the line's start (`match`)
DEFAULT_MARK = " (default)"
RECORD_LINE = re.compile(rf"^- record: ({entryid.ID}) — ", re.M)  # a record PR body's line for each record


def review_path(tid: str) -> str:
    """The review record of `tid` in the repo's own form: three-digit ids as `TD-NNN` (`TD-058`)."""
    return f"{REVIEWS}/{entryid.norm(tid)}.md"


def _entry_texts(text: str) -> list[tuple[dict[str, Any], str]]:
    """Each entry of a joined ledger text with its own text (its heading to the next `## `), in file order. HTML
    comments go first, as `lb.entries` drops them, so a commented-out heading pairs with nothing."""
    text = lb.COMMENT_RE.sub("", text)
    bodies: dict[str, str] = {}
    for m in lb.HEADING_RE.finditer(text):
        nxt = lb.SECTION_RE.search(text, m.end())
        bodies.setdefault(m.group(1), text[m.start() : nxt.start() if nxt else len(text)])
    return [(e, bodies[e["id"]]) for e in lb.entries(text) if e["id"] in bodies]


def _decision_line(text: str) -> dict[str, Any] | None:
    """The newest Log line, in the Log's order, about the entry's decision gate (`DECISION_LINES` naming
    `decision (…)`), as ledgerboard's `LOG_SHAPES` read it; None where the Log has none."""
    last = None
    for ln in lb.log_lines(text):
        if ln.get("kind") in DECISION_LINES and str(ln.get("gate") or "").startswith("decision ("):
            last = ln
        elif ln.get("kind") == "malformed" and "decision (" in str(ln.get("text") or ""):
            last = ln  # an unreadable line about the gate is newest, and no Go: nothing is owed on a guess
    return last


def is_go(line: dict[str, Any] | None) -> bool:
    """Whether a decision gate's Log line is a Go's lift: an answer's lift (never an override's) whose label,
    case-folded and its ` (default)` mark dropped, is one of `GO_ANSWERS`."""
    if not line or line.get("kind") != "gate-lifted" or line.get("via") != "answer":
        return False
    label = str(line.get("label") or "").strip()
    label = label[: -len(DEFAULT_MARK)] if label.lower().endswith(DEFAULT_MARK) else label
    return label.strip().casefold() in GO_ANSWERS


def _head(record: str, key: str) -> re.Match[str] | None:
    return re.search(rf"^\*\*{re.escape(key)}:\*\*[ \t]*(.*)$", record, re.M)


def record_owed(root: Path | str, base: str | None = None) -> list[dict[str, Any]]:
    """The design-first entries of `root`'s ledger and archive at `base` (its `origin/<default>`) whose review
    record is owed the Go (§4.4 *The same pass records a design's Go*, TD-2222): the newest Log line about the
    decision gate is a Go's lift (`is_go`) and the record's `**Go by:**` reads `pending` or is missing, or its
    `**Decided:**` holds no date at its start. Each `{id, path, person, date, line}`: the person who answered
    (the delegate form's person), the lift line's date as the Log wrote it, and the line. A record with no
    `**Decided:**` line is `{id, path, skipped: why}`, named in the run log and never written."""
    base, text, archive = _ledger_at(root, base)
    io = ledger_mod.git_io(root, base, "docs")
    assert io is not None  # `_ledger_at` read through it
    out: list[dict[str, Any]] = []
    for e, body in _entry_texts(text) + _entry_texts(archive or ""):
        if lb.first_word(e["fields"].get("kind")).lower() != "design-first":
            continue
        path = review_path(e["id"])
        record = io[1](path)
        if record is None:
            continue
        line = _decision_line(body)
        if not is_go(line):
            continue
        assert line is not None
        decided, go = _head(record, "Decided"), _head(record, "Go by")
        if decided is None:
            out.append({"id": e["id"], "path": path, "skipped": "its record has no **Decided:** line"})
            continue
        go_owed = go is None or go[1].strip().lower() == "pending"
        if go_owed or not DATE_HEAD.match(decided[1].strip()):
            out.append({"id": e["id"], "path": path, "person": line["by"], "date": line["date"], "line": line["text"]})
    return out


def _decided(value: str, day: str) -> str:
    """A `Decided:` value with no date at its start, given `day` at its start: what it held after is kept, a
    leading `pending` and then a `,` or a lone `—` after it dropped (§4.4)."""
    rest = value.strip()
    if re.match(r"pending\b", rest, re.I):
        rest = re.sub(r"^(?:,|—(?=\s|$))\s*", "", rest[len("pending") :].lstrip())
    return f"{day} — {rest}" if rest else day


def write_record(record: str, person: str, day: str) -> str:
    """`record` with its header given the Go (§4.4): `Go by:` the person where it reads `pending` (one naming
    anyone else is left), added after `Source:`, else `Verdict:`, else `Decided:` where it is missing; a
    `Decided:` with no date at its start gets `day` there. Nothing else changes."""
    if (go := _head(record, "Go by")) is not None:
        if go[1].strip().lower() == "pending":
            record = record[: go.start()] + f"**Go by:** {person}" + record[go.end() :]
    else:
        after = _head(record, "Source") or _head(record, "Verdict") or _head(record, "Decided")
        if after is not None:
            record = record[: after.end()] + f"\n**Go by:** {person}" + record[after.end() :]
    if (d := _head(record, "Decided")) is not None and not DATE_HEAD.match(d[1].strip()):
        record = record[: d.start()] + f"**Decided:** {_decided(d[1], day)}" + record[d.end() :]
    return record


def _remote_has(root: Path | str, branch: str) -> bool:
    cp = _git(root, "ls-remote", "--heads", "origin", branch)
    if cp.returncode != 0:
        raise SweepError(_words(cp, "git ls-remote"))
    return bool(cp.stdout.strip())


def _held_by_records(root: Path | str, today_utc: date) -> dict[str, int]:
    """Each record a `record/` PR closed unmerged within the re-ask window (`lb.SWEEP_REASK_DAYS`) names in its
    body's `- record: TD-<n>` lines, by id, with that PR's number: the person's no for that window, read as
    `_held_by_notices` reads a closed notices PR's lines. A PR whose date the forge did not give holds them too."""
    held: dict[str, int] = {}
    for q in prs(root, "--search", '"- record:" in:body', extra=("body", "closedAt")):
        if reports.sweep_of(q["head"]) != "record" or q["state"] != "closed":
            continue
        try:
            day = date.fromisoformat(q["closedAt"][:10]) if q["closedAt"] else None
        except ValueError:
            day = None
        if day is None or (today_utc - day).days <= lb.SWEEP_REASK_DAYS:
            for tid in RECORD_LINE.findall(q["body"]):
                held.setdefault(tid, q["number"])
    return held


def record_pass(root: Path | str, base: str, today_utc: date) -> list[str]:
    """The record pass on `root` (§4.4 *The same pass records a design's Go*): every owed record in one PR on
    `record/<UTC date>`, from a worktree of its own, opened and never merged. Nothing while an earlier `record/`
    PR is open, nor where `record/<that day>` is on the remote or a PR has had that head; a record a closed
    record PR holds is left for the window. Its lines say what it wrote, skipped or why it wrote nothing."""
    try:
        owed = record_owed(root, base)
    except (SweepError, lb.Refused, ValueError, OSError, subprocess.SubprocessError) as e:
        return [f"record: not done — {e}"]
    said = [f"record {o['id']}: skipped — {o['skipped']}" for o in owed if o.get("skipped")]
    owed = [o for o in owed if not o.get("skipped")]
    if not owed:
        return said
    branch = f"{RECORD_BRANCH}{today_utc.isoformat()}"
    try:
        if earlier := [q for q in prs(root, state="open") if reports.sweep_of(q["head"]) == "record"]:
            return [*said, f"record: an earlier record PR #{earlier[0]['number']} is open — {len(owed)} wait for it"]
        if _remote_has(root, branch) or prs(root, "--head", branch):
            return [*said, f"record: {branch} was written today already — {len(owed)} wait for tomorrow"]
        held = _held_by_records(root, today_utc)
    except (SweepError, OSError, subprocess.SubprocessError) as e:
        return [*said, f"record: not done — {e}"]
    said += [
        f"record {o['id']}: held — record PR #{held[o['id']]} was closed unmerged" for o in owed if o["id"] in held
    ]
    owed = [o for o in owed if o["id"] not in held]
    if not owed:
        return said
    try:
        with Tree(root, base, branch) as tree:
            for o in owed:
                f = tree / o["path"]
                f.write_text(write_record(f.read_text(), o["person"], o["date"]))
            # no ledger id: the merge gate's `ledger` row refuses a title naming one on a PR touching no ledger file
            subject = f"reviews: record pass {today_utc.isoformat()} — {len(owed)} records"
            body = "\n".join(
                [
                    "The home's record pass (design §4.4 *The same pass records a design's Go*, TD-2222) writes the Go "
                    "of each lifted design on its review record.",
                    "",
                    *[f"- record: {o['id']} — {o['line']}" for o in owed],
                    "",
                    "Check each record against its entry's newest decision gate line on the base before merging.",
                ]
            )
            url = _ship(root, tree, branch, base.removeprefix("origin/"), subject, body)
    except (SweepError, OSError, subprocess.SubprocessError) as e:
        return [*said, f"record: not done — {e}"]
    return [*said, f"record: opened {url} — {len(owed)} records"]


def sweep(
    root: Path | str,
    others: list[Path | str],
    *,
    today_utc: date,
    today_local: date,
    by: str,
    host: dict[str, Any] | None = None,
    login: str | None = None,
    handed: Collection[int] = (),
    save: Callable[[str, dict[str, Any] | None], None] | None = None,
    now: datetime | None = None,
    reserve: Reserve | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """One sweep of `root`: `(reading, None)` — the plan with `applied`, its lines — or `(None, why)`."""
    try:
        p = plan(root, others, today_utc=today_utc, today_local=today_local, host=host)
    except (SweepError, lb.Refused, OSError, subprocess.SubprocessError) as e:
        return None, str(e)
    applied = apply(
        root, p, today_utc=today_utc, today_local=today_local, by=by, login=login, handed=handed, save=save, now=now,
        reserve=reserve,
    )  # fmt: skip
    try:
        applied += record_pass(root, p["base"], today_utc)
    except Exception as e:  # noqa: BLE001 — the record pass never loses the sweep's own writes from the reading
        applied.append(f"record: not done — {e!r}")
    return {**p, "applied": applied}, None


def host_log_sweep(
    root: Path | str,
    *,
    today_utc: date,
    by: str,
    host: dict[str, Any],
    login: str | None = None,
    handed: Collection[int] = (),
    save: Callable[[str, dict[str, Any] | None], None] | None = None,
    now: datetime | None = None,
    stuck_before: Collection[Mapping[str, str]] = (),
) -> tuple[dict[str, Any] | None, str | None]:
    """What a home that does not do the repo's shared work sweeps (§4.4c *A wait each home answers from its own
    log*, TD-4141): each open `host-log` gate asked of this home's own log, and those that passed lifted by the
    sweep's road. No other check, no `until`, no board and no record. `(reading, None)`: `checks`, `lifts`, the
    run's `applied` lines and `stuck`, each `{id, gate, why}` this log answered and could not lift (a reading of
    *error*, a lift the writer refuses); or `(None, why)`. `stuck_before` is the last reading's `stuck`: where the
    lifts could not all be landed, one of them stays stuck, since this reading is not clear of it."""
    try:
        base, text, _ = _ledger_at(root)
        rows = host_log_rows(root, base, text, [], host)
    except (SweepError, lb.Refused, OSError, subprocess.SubprocessError) as e:
        return None, str(e)
    lifts, stuck = [], []
    for r in rows:
        gate = f"event ({r['name']})"
        if r["outcome"] == "passed":
            lifts.append({"id": r["id"], "gate": gate, "kind": "event", "evidence": r["evidence"]})
        elif r["outcome"] == "error":
            stuck.append({"id": r["id"], "gate": gate, "why": str(r.get("why") or "")})
    said: list[str] = []
    if lifts:
        said, failed, landed = _land_lifts(
            root, base, lifts, by, today_utc=today_utc, login=login, handed=handed, save=save, now=now
        )
        stuck += [{"id": x["id"], "gate": x["gate"], "why": why} for x, why in failed]
        if not landed:
            unsettled = {(x["id"], x["gate"]) for x in lifts} - {(s["id"], s["gate"]) for s in stuck}
            stuck += [dict(s) for s in stuck_before if (s["id"], s["gate"]) in unsettled]
    return {"checks": rows, "lifts": lifts, "stuck": stuck, "applied": said, "to_file": {}, "to_close": {}}, None


def summary(got: dict[str, Any]) -> str:
    """One log line for a reading: what it checked and planned, and each write's line."""
    filed = sum(len(v) for v in got["to_file"].values())
    closed = sum(len(v) for v in got["to_close"].values())
    lifts = ", ".join(f"{x['id']} {x['gate']}" for x in got["lifts"]) or "none"
    line = f"{len(got['checks'])} event check(s); lifts: {lifts}; {filed} item(s) to file, {closed} to close"
    if got.get("builds"):
        line += f", {len(got['builds'])} build entr(ies)"
    return line + "".join(f"\n  → {a}" for a in got.get("applied") or [])


ELIGIBLE, SWEEP = eligible, sweep  # the real functions, which the test suite's guard replaces (tests/conftest.py)
