"""The promote's readings and its intent files (design §6 *Promote*, §5 `promote:`, TD-132 slice 1).

A repo's live copy is made from `main` by a person's press or the home's policy, never by a
session. This module is the part that runs in a thread and returns plain data: the repo's
`promote:` block (the one key of `.shiftlead.yml` the host agent reads, by key alone), the three
readings — **live** from `check`, **main** after the home's own `git fetch origin main`, **checks**
from `gh` — the three preconditions as one function, and the run itself, detached, with its intent
file written before it starts. The agent's `PromoteMixin` decides when; nothing here keeps state
beyond the files under `~/.shiftlead/promotes/<repo>/`.

Every run starts in a detached worktree of the checkout at its commit, `~/.shiftlead/promotes/<repo>/tree`
(TD-2314), so the person's checkout is never moved nor asked; a rollback (§6 *A rollback*, TD-226) is the
same run at an older commit of main, and one that concludes writes `held.json`, and the policy starts nothing for the
repo while it stands.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from sessionorc import balance, build, cadence, gitinfo, ledgerboard, ownscope, paths, reports, yamltext
from sessionorc.instants import instant

log = logging.getLogger(__name__)

PROMOTE_EVERY = 300.0  # seconds between full readings: the reports' cadence (§6)
PROMOTE_WATCH = 15.0  # seconds between `check` reads while a run is in flight
PROMOTE_SETTLE = 600.0  # main must stand still this long before `auto` promotes (§6)
PROMOTE_MAX_WAIT = 1800.0  # or main has been ahead of live this long, still or not (§6, TD-581)
PROMOTE_BOUND = 1200.0  # a run past this is killed and failed (§6)
PROMOTE_STALE = 7200.0  # a wait under `auto` past this is told (§6 *A wait that stands is told*, TD-2314)
PRECHECK_BOUND = 1200.0  # a precheck on main's head past this is killed (§6 *The precheck on main*)
SLOT_WAIT_BOUND = 3600.0  # a run waiting this long for a suite slot is ended as no failure (§6 *Suites at once*)
SUITE_WAIT_WORDS = "main waits for a suite slot"  # in place of *prechecking <sha7>* (§6 *Suites at once*)
PRECHECK_GRACE = 5.0  # seconds between the TERM to a precheck's group and the KILL
SMOKE_BOUND = 600.0  # a smoke past this is killed and failed; from its start, the only clock (§6 *The smoke*)
CHECK_TIMEOUT = 60.0
GIT_TIMEOUT = 60.0
GH_TIMEOUT = 30.0
KEYS = ("run", "check")
OPTIONAL = ("smoke",)  # run once `check` reads the commit (§6 *The smoke*, TD-804)
SMOKE_MARK = "── smoke ──"
SMOKE_TOLD = "smoke passed; "  # a passing smoke's last line, what it told after it, rides the note (TD-881)
TOLD_CAP = 1000  # the most of it a note carries
SMOKE_NO_VERDICT = 75  # sysexits' temporary failure: the smoke cannot judge the build (§6, TD-2513)
SMOKE_NO_VERDICT_SAID = "smoke could not judge:"  # its own opening, dropped from the failure's why
SMOKE_LAST = 20  # the smoke's last non-empty lines its wrapper keeps in `smoke.json` (TD-1032)
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
HEX_RE = re.compile(r"^[0-9a-f]{7,40}$")  # a rollback's commit: its hex in full or a prefix of seven or more
# this agent's own runs by pid: held so `subprocess` never reaps one behind `alive`'s back (a
# dropped Popen is reaped by the next `subprocess.run` and its status lost), polled for `exit`
_procs: dict[int, subprocess.Popen[bytes]] = {}
_exits: dict[int, int] = {}
PRECHECK_CONTEXT = reports.PRECHECK_CONTEXT  # the status `precheck.py` records (design §6 *The precheck on main*)
# a check run's conclusions that are not a pass; `success`, `neutral` and `skipped` pass (design §6 *Promote*)
FAILED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}
# the verdicts on main's head's failing jobs, by checkout: `{head, read}` (`reports.classify_failing`,
# TD-686) — one sha's per checkout, so a job is read once and a new head reads afresh
_jobs: dict[str, dict[str, Any]] = {}
_seen: dict[str, str | None] = {}  # main's precheck status as `read_checks` last read it, by root (TD-1386)


def block(root: str | Path, at: str | None = None) -> dict[str, str] | None:
    """The repo's `promote: {run, check[, smoke]}` as main's head has it (design §6 precondition (1), *The
    block is main's too*; TD-2314): `git show <at>:.shiftlead.yml`, `at` main's head as the pass read it,
    else `origin/main` as last fetched — never the checkout's file, so a branch checked out there without
    the block, or with a broken one, neither hides the repo's row nor changes `run`, `check` or `smoke`.
    None when there is no `origin/main`, no file at main's head or no such key. Raises ValueError, saying
    why, when the file or the block cannot be used — the caller logs it and skips the repo; it is never
    fatal to the tick. The rest of the file is the clients'."""
    return _read_block(root, at)[0]


def _read_block(root: str | Path, at: str | None = None) -> tuple[dict[str, Any] | None, bool]:
    """`block`'s read, with whether `git show` gave the file: False where it exited non-zero, which is no file as
    much as a git that was killed or refused the checkout, so its None is not one to keep (`block_kept`)."""
    ref = f"{at or 'origin/main'}:{paths.REPO_FILE}"
    try:
        cp = subprocess.run(
            ["git", "-C", str(root), "show", ref], capture_output=True, text=True, timeout=GIT_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError(f"{ref} cannot be read: {type(e).__name__}") from None
    if cp.returncode != 0:
        return None, False  # no origin/main yet, or no file at main's head: no block, as for a repo without one
    return _parse_block(cp.stdout, ref), True


_kept_blocks: dict[str, tuple[tuple[Any, ...], dict[str, str] | None]] = {}  # `block_kept`'s, by root (TD-4825)


def _main_stamp(root: str | Path) -> tuple[Any, ...] | None:
    """What moves when `origin/main` does: the stat of its loose ref and of `packed-refs`, each None where absent
    (git writes both by a rename). None, so nothing is kept, where that does not tell it: a `.git` that is no
    directory, or a reftable."""
    git = Path(root) / ".git"
    if not git.is_dir() or (git / "reftable").exists():
        return None
    out: list[Any] = []
    for f in (git / "refs" / "remotes" / "origin" / "main", git / "packed-refs"):
        try:
            st = f.stat()
        except FileNotFoundError:
            out.append(None)
        except OSError:
            return None
        else:
            out.append((st.st_mtime_ns, st.st_size, st.st_ino))
    return tuple(out)


def block_kept(root: str | Path) -> dict[str, str] | None:
    """`block(root)` for a page (design §4.5 *The Settings page's own time*, TD-4825): what a `git show` that
    gave the file read is kept by the ref it was read from, so a page starts no git process for such a repo while
    its `origin/main` has not moved. A failure is not kept: a ValueError is raised, a `git show` that exited
    non-zero answers None, and both are asked again."""
    stamp = _main_stamp(root)  # before the read: a ref that moves during it is read again next time
    held = _kept_blocks.get(str(root))
    if stamp is not None and held is not None and held[0] == stamp:
        return held[1]
    got, answered = _read_block(root)
    if stamp is not None and answered:
        _kept_blocks[str(root)] = (stamp, got)
    return got


def block_at(tree: str | Path) -> dict[str, str] | None:
    """The `promote:` block of the file in `tree` itself, read by path: a run's own tree, whose `run` a
    promote starts and whose `smoke` it runs (§6 *How it reaches `run`*, *The smoke*). As `block`."""
    f = paths.repo_file(tree)
    try:
        text = f.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError(f"{f} cannot be read: {type(e).__name__}") from None
    return _parse_block(text, str(f))


def _parse_block(text: str, where: str) -> dict[str, Any] | None:
    try:
        doc = yamltext.load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"{where} cannot be read: {type(e).__name__}") from None
    if not isinstance(doc, dict) or doc.get("promote") is None:
        return None
    value = doc["promote"]
    if not isinstance(value, dict):
        raise ValueError(f"{where}: promote must be a mapping (run, check)")
    out: dict[str, Any] = {
        k: value.get(k).strip() for k in KEYS + OPTIONAL if isinstance(value.get(k), str) and value.get(k).strip()
    }
    if "each_home" in value:  # `true`: each home promotes a copy of its own (§4.4c *Work that belongs to no team*)
        if not isinstance(value["each_home"], bool):
            raise ValueError(f"{where}: promote.each_home must be true or false (design §5)")
        out["each_home"] = value["each_home"]
    missing = [k for k in KEYS if k not in out]
    if missing:
        raise ValueError(f"{where}: promote needs {' and '.join(missing)} (design §5)")
    return out


def _git(root: str | Path, *args: str, timeout: float = GIT_TIMEOUT) -> tuple[str | None, str]:
    """`(stdout stripped, "")` or `(None, why)`."""
    try:
        env = gitinfo.read_only_env() if args[:1] == ("status",) else None
        cp = subprocess.run(
            [*gitinfo.GIT, "-C", str(root), *args], capture_output=True, text=True, timeout=timeout, env=env
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"git {args[0]}: {type(e).__name__}"
    if cp.returncode != 0:
        # git's first `fatal:`/`error:` line says what went wrong; its last may be advice (*… and the
        # repository exists.*, TD-322), so it is kept only when no line carries either prefix
        lines = [ln.strip() for ln in (cp.stderr or "").splitlines() if ln.strip()] or ["failed"]
        why = next((ln for ln in lines if ln.startswith(("fatal:", "error:"))), lines[-1])
        return None, f"git {args[0]}: {why[:200]}"
    return cp.stdout.strip(), ""


def read_live(root: str | Path, check: str) -> tuple[str | None, str]:
    """`check` run in the checkout: one full commit on stdout and exit 0 → `(sha, "")`; anything
    else → `(None, why)`, the reason its stderr gives (§5: *live: unknown — <reason>*)."""
    try:
        cp = subprocess.run(
            check, shell=True, cwd=str(root), capture_output=True, text=True, timeout=CHECK_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"check could not run: {type(e).__name__}"
    if cp.returncode != 0:
        return None, ((cp.stderr or "").strip().splitlines() or [f"check exited {cp.returncode}"])[-1][:200]
    sha = (cp.stdout or "").strip().lower()
    if not SHA_RE.match(sha):
        return None, "check did not print one full commit"
    return sha, ""


def read_main(root: str | Path, fetch_why: str | None = None) -> dict[str, Any]:
    """After the home's own `git fetch origin main` (a policy that acts is not hostage to whoever
    last fetched): `main` (origin/main's head), `moved` (its committer time — when main last moved,
    for the settle and the row's age; a squash merge on GitHub stamps it), and `tree`, None when
    the checkout is on main's head with no tracked file changed, or the text of why not — asked only
    by the precheck on main's start (§6 *The precheck on main*, *When*: `precheck.py` reads its command
    from the tree it starts in), never by the promote, and blind to untracked files (TD-2314). A
    failed fetch is `fetch_why` beside the last-fetched main, never a missing one. Reads only:
    no checkout, no reset. `fetch_why` is the pull's own fetch of main this pass (§6 *Pull*: one
    fetch per repo per pass), `""` when it went through; None fetches here."""
    out: dict[str, Any] = {}
    why = fetch_why if fetch_why is not None else _git(root, "fetch", "-q", "origin", "main")[1]
    if why:
        out["fetch_why"] = why
    line, why = _git(root, "log", "-1", "--format=%H %cI", "origin/main")
    if line is None or " " not in line:
        return {**out, "main": None, "main_why": why or "origin/main has no commit"}
    out["main"], out["moved"] = line.split(" ", 1)
    head, why = _git(root, "rev-parse", "HEAD")
    status, why2 = _git(root, "status", "--porcelain", "--untracked-files=no")
    if head is None or status is None:
        out["tree"] = f"the checkout cannot be read: {why or why2}"
    elif head != out["main"]:
        branch, _ = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        out["tree"] = f"the checkout is on {branch or head[:7]} at {head[:7]}, not main's head {out['main'][:7]}"
    elif status:
        n = len(status.splitlines())
        out["tree"] = f"the checkout has {n} uncommitted change{'' if n == 1 else 's'}"
    else:
        out["tree"] = None
    return out


def ahead(root: str | Path, live: str | None, main: str | None) -> int | None:
    """How many commits main holds that live does not; None when it cannot be said."""
    if not live or not main:
        return None
    n, _ = _git(root, "rev-list", "--count", f"{live}..{main}")
    return int(n) if n and n.isdigit() else None


def promoter(last_run: dict[str, Any]) -> str:
    """What a concluded run went live by, as the Repo page's divider words it (§6 *Promote*, TD-904):
    *rollback* for a rollback (a `last.json` from before `kind` was kept: one a failed smoke started),
    *auto* for the policy, *you* for a press — a person's, or a person's own shell by its name."""
    if last_run.get("kind") == "rollback" or last_run.get("by") == "smoke":
        return "rollback"
    return "auto" if last_run.get("by") == "auto" else "you"


def read_since(root: str | Path, live: str | None, main: str | None, repo: str | None = None) -> dict[str, Any]:
    """The build chip's readings (§6 *Promote*, §4.5a; TD-539) and the live divider's (TD-904): `live_at`, live's
    committer time; `pending`, every commit of main past live as `{sha, subject}`, newest first, up to
    `build.PENDING_CAP` with `pending_more` 1 past it (the chip lists the first `build.PENDING_SHOWN`) — empty
    when live is main's head; and `promoted`, `{sha, subject, at, by}`: the live commit and its subject, with
    when and by what it went live from `repo`'s `last.json` when that names the live commit, else `at` and `by`
    None, as for a copy installed by hand. A failed read, or an unknown live or main, leaves a field absent."""
    out: dict[str, Any] = {}
    at, subject = build.commit_at(str(root), live)
    if at:
        out["live_at"] = at
        done = (last(repo) if repo else None) or {}
        mine = bool(done.get("sha")) and done.get("sha") == live
        out["promoted"] = {
            "sha": live,
            "subject": subject,
            "at": done.get("at") if mine else None,
            "by": promoter(done) if mine else None,
        }
    got = build.pending(str(root), live, main)
    if got is not None:
        out["pending"], out["pending_more"] = got
    return out


def read_ahead_since(root: str | Path, live: str | None, main: str | None, blocks: str | None = None) -> str | None:
    """`ahead_since` (§6 *Promote*, TD-581): when main first moved past the live commit — the
    committer time of the oldest commit on main's first-parent line that live does not hold (a squash
    merge stamps it), so the cap, like the settle, survives a restart of the home. While a failure
    stands whose `blocks` main's head has moved past (TD-1554), when main first moved past `blocks`
    instead — the first commit of `blocks..main` — so a failed commit that sat ahead of live does not
    spend the next merge's cap. None when live is main's head, either is unknown, or git cannot say."""
    if not live or not main or live == main:
        return None
    # only a `blocks` live has not reached: a hand install past it leaves `live..main` the later move
    ahead_of_live = blocks and blocks != live and not moved_past(root, blocks, live)
    since = blocks if ahead_of_live and moved_past(root, blocks, main) else live
    out, _ = _git(root, "log", "--first-parent", "--format=%cI", f"{since}..{main}")
    lines = (out or "").splitlines()
    return lines[-1].strip() if lines else None


def moved_past(root: str | Path, blocks: str | None, main: str | None) -> bool:
    """Main's head has moved past a failure's `blocks` (§6 *Promote*, TD-1554): `blocks` an ancestor of
    main's head and not main's head itself (`git merge-base --is-ancestor`) — the test the reading's
    clear and `ahead_since` use. False when either is unknown or git cannot say."""
    if not blocks or not main or blocks == main or not SHA_RE.match(str(blocks)):
        return False
    try:
        cp = subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", str(blocks), str(main)],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False
    return cp.returncode == 0


def blocks_of(f: dict[str, Any] | None) -> str | None:
    """The commit a failure blocks (§6 *Promote*, TD-1554): `failed.json`'s `blocks`, or its `sha` in one
    written before `blocks` was."""
    if not f:
        return None
    got = f.get("blocks") if "blocks" in f else f.get("sha")
    return str(got) if got else None


def _gh_json(root: str | Path, path: str) -> tuple[Any, str | None]:
    """`gh api <path>`'s JSON, or `(None, why)`."""
    try:
        cp = subprocess.run(
            ["gh", "api", path], capture_output=True, text=True, timeout=GH_TIMEOUT, cwd=str(root),
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"gh could not be asked: {type(e).__name__}"
    if cp.returncode != 0:
        return None, ((cp.stderr or "").strip().splitlines() or ["gh api failed"])[-1][:200]
    try:
        return json.loads(cp.stdout or "{}"), None
    except json.JSONDecodeError:
        return None, "gh api printed something that is not JSON"


def read_checks(  # noqa: C901 — TD-3728
    root: str | Path, sha: str, keep: bool = True, rule: bool = False
) -> tuple[str, str, dict[str, Any] | None, str | None]:
    """The CI verdict on `sha`: the check runs of `commits/<sha>/check-runs` and the commit statuses of
    `commits/<sha>/status` (its `statuses`, never its combined `state`) folded — `green` when every run
    and status has concluded and none failed (a status's `failure` or `error` fails it, `pending` keeps
    it pending), `pending`, `failed`, or `unknown` with why (no `gh`, no remote, a rate limit, no run and
    no status at all — a commit nothing has looked at is not a green one) — then `checks_not_run`, then
    `precheck` (design §6 *Promote*, TD-1033). Failing runs that are all Actions jobs that never started
    read `unknown`, *CI never ran: <reason>*, with `{reason, kind, runs}` as the third; a real failure
    beside them is still `failed` (§4.4 *CI that never started is the person's*, TD-686). The jobs'
    verdicts are kept per sha (`_jobs`), so a job is read once.

    Main's head (`keep`) where the repo sets `precheck` (`cadence.precheck_command` on `origin/main`) is
    green only when it also carries a `cadence/precheck` that succeeded, which outranks never-started runs
    (then no `checks_not_run`); `precheck` is what the status read found — `absent`, `success`, `failure`,
    `pending` or `unread` — and None where `precheck` is unset or `docs/cadence.toml` does not parse (the
    reading `unknown` with that why). `keep=False` (a rollback's commit) neither reads `precheck` nor reads
    or replaces main's kept verdicts; `rule=True` with it (a commit of main that is not its head: the
    newest green commit's read, §6 *The newest green commit*, TD-2405) reads the precheck rule as main's
    head's read does and still leaves `_seen` and `_jobs` alone. Only a checkout whose `origin` is GitHub
    reads its jobs. Main's read (`keep`) leaves in `_seen` the `cadence/precheck` status's state, id and
    `updated_at`, as the witness log compares them between passes (§4.4 *The kinds*, TD-1386), or None where
    the head carries none."""
    command, toml_why = None, None
    if keep or rule:
        from sessionorc import board  # the checkout's default branch, as the pull reads it

        command, toml_why = cadence.precheck_command(root, f"origin/{board.default_branch(Path(root))}")
    if toml_why:
        return "unknown", toml_why, None, None
    got, why = _gh_json(root, f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?per_page=100")
    unread = "unread" if command else None  # the status read never made: what it would find is not known
    if why:
        return "unknown", why, None, unread
    runs = got.get("check_runs") if isinstance(got, dict) else None
    if not isinstance(runs, list):
        return "unknown", "gh api printed something that is not the check runs", None, unread
    got, why = _gh_json(root, f"repos/{{owner}}/{{repo}}/commits/{sha}/status?per_page=100")
    statuses = got.get("statuses") if isinstance(got, dict) else None
    if not why and not isinstance(statuses, list):
        why = "gh api printed something that is not the commit statuses"
    if why:
        return "unknown", why, None, unread
    runs = [r for r in runs if isinstance(r, dict)]
    statuses = [s for s in statuses if isinstance(s, dict)]
    precheck: str | None = None
    if command:
        mine = [s for s in statuses if s.get("context") == PRECHECK_CONTEXT]
        state = str(mine[0].get("state") or "") if mine else ""  # newest first, one per context
        precheck = "failure" if state == "error" else state if state in ("success", "failure", "pending") else "absent"
        if keep:
            top = mine[0] if mine else {}
            _seen[str(root)] = f"{state} {top.get('id')} {top.get('updated_at') or ''}".strip() if mine else None
    if not runs and not statuses and precheck != "absent":
        return "unknown", f"no check runs on {sha[:7]}", None, precheck
    failing = [r for r in runs if r.get("status") == "completed" and r.get("conclusion") in FAILED]
    not_run = None
    if failing and reports.GITHUB_ORIGIN.search(reports.git_origin(root)):
        items = []
        for r in failing:  # a check run's id is its job's; its run is in the job's URL
            m = reports.JOB_URL.search(str(r.get("details_url") or r.get("html_url") or ""))
            job = r.get("id") if m and isinstance(r.get("id"), int) else None
            items.append({"name": str(r.get("name") or ""), "run": int(m[1]) if m else None, "job": job})
        kept = _jobs.get(str(root)) if keep else None
        not_run, _, jobs = reports.classify_failing(root, items, sha, kept, GH_TIMEOUT)
        if keep:
            _jobs[str(root)] = jobs
    if not_run and precheck == "success":  # the precheck is the check: never-started runs checked nothing
        failing, not_run = [], None
    if (failing and not_run is None) or any(s.get("state") in ("failure", "error") for s in statuses):
        return "failed", "", None, precheck
    if not_run:
        return "unknown", f"CI never ran: {not_run['reason']}", not_run, precheck
    if precheck == "absent":
        return "unknown", f"no {PRECHECK_CONTEXT} on {sha[:7]}", None, precheck
    if any(r.get("status") != "completed" for r in runs) or any(s.get("state") == "pending" for s in statuses):
        return "pending", "", None, precheck
    return "green", "", None, precheck


def unmet(reading: dict[str, Any], press: bool = False, kind: str = "promote") -> tuple[str, str] | None:
    """The first of §6's three preconditions the reading does not meet, as `(name, text)`, or None.
    (1) `main` — main's head read, the commit the run's tree is made at; the person's checkout is not
    asked (TD-2314), so `reading["tree"]` is the precheck on main's alone; (2) `checks` — green, which a
    person's press goes through (`press=True` skips it; the reply says what the checks read);
    (3) `inflight` / `failed` — nothing in flight, and for the policy alone no failure standing whose
    `blocks` is main's head: a failure blocks only the commit it failed at, and never refuses a press
    (§6 *Promote*, TD-1554). Then the rollback's `held`, which stops the policy and never a press (§6
    *The hold*). `kind` is kept for the callers; a promote and a rollback are asked the same."""
    if not reading.get("main"):
        return "main", f"main cannot be read: {reading.get('main_why') or 'unknown'}"
    if not press and reading.get("checks") != "green":
        why = reading.get("checks_why")
        return "checks", f"checks on main are {reading.get('checks') or 'unknown'}" + (f": {why}" if why else "")
    if reading.get("inflight"):
        f = reading["inflight"]
        what = "rollback" if f.get("kind") == "rollback" else "promote"
        return "inflight", f"a {what} of {str(f.get('sha', ''))[:7]} is in flight"
    if not press and (b := blocks_of(reading.get("failed"))) and b == reading.get("main"):
        return "failed", f"a failure blocks {b[:7]}: auto retries once main moves past it"
    if not press and (h := reading.get("held")):
        return "held", (
            f"live was rolled back to {str(h.get('sha', ''))[:7]} from {str(h.get('from') or 'unknown')[:7]}: "
            "nothing is promoted by itself until the person promotes"
        )
    return None


def resolve(root: str | Path, commit: str) -> tuple[str | None, str]:
    """A rollback's commit, resolved in the checkout after the home's fetch (§6 *Which commit*):
    `(full sha, "")`, or `(None, why)` when it is not hex (a branch, a tag or `HEAD~1` would be read
    in the person's checkout, not on main), names no commit or more than one, or is not an ancestor
    of `origin/main` (a branch is never promoted). Whether it is live already is the caller's."""
    x = (commit or "").strip().lower()
    if not HEX_RE.match(x):
        return None, (
            f"{commit!r} is not a commit's hex (seven to forty of 0-9a-f): a branch, a tag or HEAD~n would be "
            "read in the checkout, not on main"
        )
    sha, _ = _git(root, "rev-parse", "--verify", "--quiet", f"{x}^{{commit}}")
    if not sha:
        objs, _ = _git(root, "rev-parse", f"--disambiguate={x}")
        commits = [o for o in (objs or "").split() if _git(root, "cat-file", "-t", o)[0] == "commit"]
        if len(commits) > 1:
            return None, f"{x} names {len(commits)} commits: give more of it"
        return None, f"{x} names no commit in {root}"
    try:
        cp = subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", sha, "origin/main"],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"git merge-base: {type(e).__name__}"
    if cp.returncode == 1:
        return None, f"{sha[:7]} is not on main: a branch is never promoted (a hotfix is a merge, then a press)"
    if cp.returncode != 0:
        return None, "git merge-base: " + ((cp.stderr or "").strip().splitlines() or ["failed"])[-1][:200]
    return sha, ""


# -- the intent files (§6: `~/.shiftlead/promotes/<repo>/`) ---------------------------------------


def repo_dir(repo: str) -> Path:
    return paths.home() / "promotes" / repo


def built_here(root: str, source: str) -> bool:
    """Whether a build made from `source` is the repo's: from its checkout `root`, or from the tree the home makes for
    that repo's runs (§6 *How it reaches `run`*). Both are compared resolved; the repo is named by `root`."""
    want = os.path.realpath(source)
    return want in (os.path.realpath(root), os.path.realpath(repo_dir(Path(root).name) / "tree"))


def _read(f: Path) -> dict[str, Any] | None:
    try:
        v = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def _write(f: Path, value: dict[str, Any]) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=1), encoding="utf-8")
    tmp.replace(f)


def inflight(repo: str) -> dict[str, Any] | None:
    return _read(repo_dir(repo) / "inflight.json")


def failed(repo: str) -> dict[str, Any] | None:
    return _read(repo_dir(repo) / "failed.json")


def last(repo: str) -> dict[str, Any] | None:
    """`last.json` `{sha, from, at, by, kind, done}`: the run whose `check` last read its commit, `from` what
    `check` read before it — where `--back` goes (§6 *Which commit*) — and `done`, the time it concluded,
    set only once a run finished at its commit (§6 *The live ref*, TD-1554)."""
    return _read(repo_dir(repo) / "last.json")


def finished(repo: str, live: str | None) -> bool:
    """A run finished at `live` (§6 *The live ref*, TD-1554): `last.json` names it with `done` set. A
    `last.json` without `done` (a failed run, or one written before `done` was) reads as not finished."""
    got = last(repo) or {}
    return bool(live) and got.get("sha") == live and bool(got.get("done"))


def held(repo: str) -> dict[str, Any] | None:
    """`held.json` `{sha, from, main, at}`, with `by` and `why` when a failed smoke started the rollback:
    a rollback concluded, and the policy waits for the person."""
    return _read(repo_dir(repo) / "held.json")


# -- the wait after the shared work moves here (§4.4c *`auto` waits for one press after a move*) ----------


def moved(repo: str) -> dict[str, Any] | None:
    """`moved.json` `{name, at, ended}`: the repo's shared work came here from `name` (None: from nobody named, to a
    home that has no promote of its own of it) at `at`. `ended` null: `auto` waits for the person's press."""
    return _read(repo_dir(repo) / "moved.json")


def note_move(repo: str, name: str | None, now: datetime) -> None:
    _write(repo_dir(repo) / "moved.json", {"name": name, "at": now.isoformat(), "ended": None})


def end_move(repo: str, now: datetime) -> None:
    """A promote the person pressed finished, or live reads as main's head: the mark is kept as ended."""
    got = moved(repo)
    if got and not got.get("ended"):
        _write(repo_dir(repo) / "moved.json", {**got, "ended": now.isoformat()})


def move_wait(repo: str, named: bool, at_main: bool, now: datetime) -> dict[str, Any] | None:
    """The standing wait of a repo this home promotes for all homes, or None. A home `shared.json` names (`named`)
    with no mark and no `last.json` of the repo writes one with no name, once: a home with no team, listed nowhere,
    may have been promoting until then. `at_main`, live and main's head both read on this pass and equal, ends the
    wait."""
    got = moved(repo)
    if got is None:
        if not named or last(repo):
            return None
        note_move(repo, None, now)
        got = moved(repo) or {}
    if got.get("ended"):
        return None
    if at_main:
        end_move(repo, now)
        return None
    return got


def move_standing(r: Mapping[str, Any]) -> Any:
    """A reading's `move_wait` where it is what `auto` waits on, as the Inbox row and `ao promote status` say it: under
    `auto`, with no hold and nothing in flight; else None."""
    return r.get("move_wait") if r.get("auto") and not (r.get("held") or r.get("inflight")) else None


def move_words(wait: Any, repo: str, now: datetime) -> str:
    """The row's and `ao promote status`'s words for `move_wait`, "" for none."""
    if not isinstance(wait, dict):
        return ""
    head = "auto waits for one press here: "
    if not wait.get("name"):
        return f"{head}this home has not promoted {repo} before, and another may have held it back"
    t = instant(wait.get("at"))
    if t is None:
        return f"{head}{wait['name']} promoted {repo} until the shared work moved, and may have held it back"
    here = t.astimezone()
    when = here.strftime("%H:%M" if here.date() == now.astimezone().date() else "%m-%d %H:%M")
    return f"{head}{wait['name']} promoted {repo} until {when}, and may have held it back"


def drop_tree(root: str | Path, repo: str) -> None:
    """Remove the worktree an earlier run left (§6 *How it reaches `run`*): it stays until the next
    promote or rollback of the repo starts, since what was installed from it may name it."""
    t = repo_dir(repo) / "tree"
    if t.exists():
        _git(root, "worktree", "remove", "--force", str(t))
        if t.exists():  # not the checkout's worktree any more, or never was: the directory alone
            shutil.rmtree(t, ignore_errors=True)
    _git(root, "worktree", "prune")


def make_tree(root: str | Path, repo: str, sha: str) -> Path:
    """A detached worktree of the checkout at `sha`: the one write a run makes to a repo — an
    entry in its worktree list, touching no branch, no index and no file of the person's tree.
    Raises ValueError, saying why, when git cannot make it."""
    t = repo_dir(repo) / "tree"
    t.parent.mkdir(parents=True, exist_ok=True)
    _, why = _git(root, "worktree", "add", "-q", "--detach", str(t), sha, timeout=CHECK_TIMEOUT * 5)
    if why:
        raise ValueError(f"the run's worktree cannot be made: {why}")
    return t


def clear(repo: str, which: str) -> None:
    with suppress(FileNotFoundError):
        (repo_dir(repo) / f"{which}.json").unlink()


def start(
    root: str | Path,
    repo: str,
    sha: str,
    run: str | None,
    by: str,
    n: int | None,
    kind: str = "promote",
    frm: str | None = None,
    why: str | None = None,
    main: str | None = None,
    green: bool = False,
) -> dict[str, Any]:
    """Start `run` detached from the agent's process group (for this repo the run restarts the agent
    that started it), output to `<sha>.log`, in a detached worktree at `sha` for a promote and a
    `rollback` alike (§6 *How it reaches `run`*, TD-2314), a tree an earlier run left removed first.
    A promote's `run` is read from that tree's own `.shiftlead.yml` (the `run` argument is not used for
    it, and may be None); a rollback's is the `run` given, main's head's. `run` is handed
    `SHIFTLEAD_PROMOTE_SHA`, `_FROM` (`frm`, what is live; empty when unread) and `_ROOT` (the checkout). The intent
    file is written **before** the start and gains
    the pid after, so an agent that dies in between still finds it; `n` is how many commits it
    makes live, for the note. `smoke` is read here from the tree the run starts in and kept on the
    intent (§6 *The smoke*); `why` is a failed smoke's,
    on the rollback it starts; `main` is main's head as the press read it, which a failed person's
    rollback blocks (§6 *Promote*, TD-1554). **Every start clears a failure standing** (TD-1554), once the
    intent is written with the pid — but a `green` start (the newest green commit's press, §6 *The newest
    green commit*, TD-2405), which writes `green: true` on the intent, clears only one whose `blocks` is
    its own commit: it says nothing of main's head. The caller holds the agent's promote lock. Returns the
    intent. Raises ValueError when the worktree cannot be made or a promote's tree has no usable `run`, OSError when
    `run` cannot be spawned — either way with no intent left and a failure standing as it was."""
    d = repo_dir(repo)
    d.mkdir(parents=True, exist_ok=True)
    drop_tree(root, repo)
    tree = make_tree(root, repo, sha)
    if kind != "rollback":
        own = block_at(tree)  # the file that is installed (§6 *How it reaches `run`*)
        if own is None:
            raise ValueError(f"{sha[:7]} has no promote: block in its {paths.REPO_FILE}")
        run = own["run"]
    if not run:
        raise ValueError("no run to start")
    log_path = d / f"{sha}.log"
    intent: dict[str, Any] = {"sha": sha, "at": datetime.now(UTC).isoformat(), "pid": None, "log": str(log_path)}
    intent |= {"by": by, "ahead": n, "kind": kind, "from": frm, "tree": str(tree)}
    intent |= _smoke_of(root, tree, sha)
    if why:
        intent["why"] = why
    if main:
        intent["main"] = main
    if green:
        intent["green"] = True
    _write(d / "inflight.json", intent)
    env = {**os.environ, "SHIFTLEAD_PROMOTE_SHA": sha, "SHIFTLEAD_PROMOTE_FROM": frm or ""}
    env["SHIFTLEAD_PROMOTE_ROOT"] = str(root)
    try:
        with open(log_path, "ab") as out:
            p = subprocess.Popen(
                run, shell=True, cwd=str(tree), stdout=out, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True, env=env,
            )  # fmt: skip
    except OSError:
        clear(repo, "inflight")  # no intent without a run: the failure stands as it was
        raise
    intent["pid"], intent["started"] = p.pid, proc_start(p.pid)
    _procs[p.pid] = p
    _write(d / "inflight.json", intent)
    if not green or blocks_of(failed(repo)) in (None, sha):
        clear(repo, "failed")  # every start clears it (§6 *Promote*, TD-1554); a green one only its own
    return intent


def _smoke_of(root: str | Path, tree: Path, sha: str) -> dict[str, Any]:
    """`{smoke}` read from the run's tree, with `smoke_note` — *no smoke in `<sha7>`* where main's
    head's block names one and the tree's does not, *no smoke read in `<sha7>`: <why>* where the
    tree's cannot be read — for the note the run concludes with."""
    try:
        b = block_at(tree)
    except ValueError as e:
        return {"smoke": None, "smoke_note": f"no smoke read in `{sha[:7]}`: {e}"}
    if b and b.get("smoke"):
        return {"smoke": b["smoke"]}
    try:
        named = bool((block(root) or {}).get("smoke"))
    except ValueError:
        named = False
    return {"smoke": None} | ({"smoke_note": f"no smoke in `{sha[:7]}`"} if named else {})


def start_smoke(root: str | Path, repo: str, intent: dict[str, Any]) -> dict[str, Any]:
    """Start the intent's `smoke` detached in the run's tree, its output appended to the run's log
    after `── smoke ──`, through a wrapper that writes `{sha, exit, at}` to `smoke.json` when it ends
    (§6 *The smoke*): an agent restarted mid-smoke reads the result, not a lost child's exit. The
    intent gains `phase: smoke`, `smoke_pid`, `smoke_started` and `smoke_at`, and is written."""
    d = repo_dir(repo)
    clear(repo, "smoke")
    sha = str(intent.get("sha"))
    env = {**os.environ, "SHIFTLEAD_PROMOTE_SHA": sha, "SHIFTLEAD_PROMOTE_FROM": intent.get("from") or ""}
    env |= {"SHIFTLEAD_PROMOTE_ROOT": str(root), "SHIFTLEAD_PROMOTE_KIND": str(intent.get("kind") or "promote")}
    log_path = Path(str(intent.get("log")))
    with open(log_path, "a", encoding="utf-8") as out:
        out.write(f"{SMOKE_MARK}\n")
    with open(log_path, "ab") as out:
        p = subprocess.Popen(
            [sys.executable, "-c", SMOKE_WRAPPER, str(intent["smoke"]), str(d / "smoke.json"), sha, str(SMOKE_LAST)],
            cwd=str(intent.get("tree") or root), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, env=env,
        )  # fmt: skip
    _procs[p.pid] = p
    intent |= {"phase": "smoke", "smoke_pid": p.pid, "smoke_started": proc_start(p.pid)}
    intent["smoke_at"] = datetime.now(UTC).isoformat()
    _write(d / "inflight.json", intent)
    return intent


# the smoke's wrapper: the command through the shell, its output copied to the log and its last
# non-empty lines kept (each capped), then its result written beside the intent with those lines
# (TD-1032); the result waits on the shell, not the pipe, which a child it left behind may hold open
SMOKE_WRAPPER = """
import collections, json, os, subprocess, sys, threading
from datetime import UTC, datetime
p = subprocess.Popen(sys.argv[1], shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
last = collections.deque(maxlen=int(sys.argv[4]))
def copy():
    for line in p.stdout:
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
        if line.strip():
            last.append(line.decode("utf-8", "replace").strip()[:2000])
t = threading.Thread(target=copy, daemon=True)
t.start()
code = p.wait()
t.join(5)
f = sys.argv[2]
with open(f + ".tmp", "w") as out:
    json.dump({"sha": sys.argv[3], "exit": code, "at": datetime.now(UTC).isoformat(), "last": list(last)}, out)
os.replace(f + ".tmp", f)
sys.exit(code)
"""


def proc_start(pid: int) -> int | None:
    """The process's start time in clock ticks since boot (`/proc/<pid>/stat` field 22), which with
    the pid names one process: a pid read back from a file after a restart of the home may since
    have been taken by another. None where it cannot be read."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def alive(pid: Any, started: Any = None) -> bool:
    """Whether the run's process is still there. This agent's own child is polled, which reaps it,
    so an exited child reads gone and leaves its exit status; another agent's is signalled, and is
    the run's only while its start time is still `started` (when the intent recorded one)."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid not in _procs and isinstance(started, int) and proc_start(pid) not in (started, None):
        return False  # the number was taken again by another process
    if pid in _procs:
        code = _procs[pid].poll()
        if code is None:
            return True
        _exits[pid] = code
        del _procs[pid]
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill(pid: Any, started: Any = None) -> None:
    """The run's whole process group, as the stop time kills: it was started in a session of its own.
    Only while `alive` still reads it as the run, so a reused pid's group is never killed."""
    if alive(pid, started):
        with suppress(OSError):
            os.killpg(pid, signal.SIGKILL)
        p = _procs.pop(pid, None)
        if p is not None:  # this agent's own: reaped, so a killed run leaves no zombie
            with suppress(subprocess.TimeoutExpired):
                _exits[pid] = p.wait(timeout=5)


def fail(
    repo: str, intent: dict[str, Any], why: str, code: int | None = None, main: str | None = None
) -> dict[str, Any]:
    """Move the intent to `failed.json` `{sha, at, log, exit, why, by, blocks}`, and return it. A failure
    blocks only the commit it failed at, `blocks` (§6 *Promote*, TD-1554): a promote's own `sha`; the
    smoke's rollback's `from`, the commit the smoke failed on; a person's rollback's `main`, main's head as
    the press read it — or, on an intent written before it carried one, `main` (main's head as the failing
    pass reads it), else the intent's `sha`. `exit` is the run's, or `code` (a smoke's) when given. A green
    run's failure (`green: true`, §6 *The newest green commit*, TD-2405) leaves a standing `failed.json`
    whose `blocks` is another commit as it is, unwritten: it is told by its note and its log alone."""
    out = {"sha": intent.get("sha"), "at": datetime.now(UTC).isoformat(), "log": intent.get("log")}
    run_exit = _exits.pop(intent.get("pid"), None)  # None: not ours
    out |= {"exit": run_exit if code is None else code, "why": why, "by": intent.get("by")}
    if intent.get("kind") == "rollback" and intent.get("by") == "smoke":
        blocks = intent.get("from")
    elif intent.get("kind") == "rollback":
        blocks = intent.get("main") or main
    else:
        blocks = intent.get("sha")
    out["blocks"] = blocks or intent.get("sha")
    standing = blocks_of(failed(repo)) if intent.get("green") else None
    if not standing or standing == out["blocks"]:
        _write(repo_dir(repo) / "failed.json", out)
    clear(repo, "inflight")
    return out


def fail_note(repo: str, f: dict[str, Any]) -> str:
    """The `system` note a failure sends the person, beside its `fail` (§6 *Promote*, TD-1554): *promote of
    `<repo>` `<sha7>` failed — <why>*, so the reason outlives a row the next start takes away."""
    return f"promote of `{repo}` `{str(f.get('sha') or '')[:7]}` failed — {f.get('why') or 'no reason read'}"


def tail(log_path: Any, lines: int = 20) -> list[str]:
    """The log's last lines, for the failure's row."""
    try:
        text = Path(str(log_path)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


# -- the precheck on main (design §6 *The precheck on main*, TD-1038) ------------------------------


def precheck_run(repo: str) -> dict[str, Any] | None:
    """`precheck.json` `{sha, at, pid, started, log}`, with `exit` and `last` once this home saw the run
    end: main's last run, kept after it ends (how *has run on that commit* is known) and replaced only
    by the next sha's."""
    return _read(repo_dir(repo) / "precheck.json")


def precheck_pr_run(repo: str) -> dict[str, Any] | None:
    """`precheck-pr.json`: the sync pass's run on a mechanical PR (§6 *Sync* step 4, TD-1039), read
    here only so the two never run at once."""
    return _read(repo_dir(repo) / "precheck-pr.json")


def _going(f: dict[str, Any] | None) -> bool:
    return bool(f) and alive(f.get("pid"), f.get("started"))


def start_precheck(root: str | Path, repo: str, sha: str) -> tuple[dict[str, Any] | None, str | None]:
    """Start agent-cadence's `precheck.py --commit <sha>` in the checkout, located by
    `cadence.precheck_script` — `(file, None)`, or `(None, why)` with nothing started where the script is
    absent. Stdin closed, in a session of its own (`pdm run test` is a grandchild, and the bound kills
    the group), output to `precheck-<sha7>.log`; `precheck.json` is written **before** the start, so a
    home that dies in between finds a `pid: null` file, and gains the pid and its start time after.
    Raises OSError when the script cannot be spawned."""
    return _spawn_precheck(root, repo, "precheck", {"sha": sha}, ["--commit", sha], f"precheck-{sha[:7]}.log")


def start_precheck_pr(root: str | Path, repo: str, pr: int, sha: str) -> tuple[dict[str, Any] | None, str | None]:
    """The sync pass's `precheck.py --pr <pr>` on a mechanical PR at head `sha` (§6 *Sync* step 4,
    TD-1039), started as main's run is, its file `precheck-pr.json` `{pr, sha, at, pid, started, log}`
    and its output `precheck-pr<pr>-<sha7>.log`. The caller holds the agent's promote lock."""
    return _spawn_precheck(
        root, repo, "precheck-pr", {"pr": pr, "sha": sha}, ["--pr", str(pr)], f"precheck-pr{pr}-{sha[:7]}.log"
    )


def _spawn_precheck(
    root: str | Path, repo: str, name: str, f: dict[str, Any], args: list[str], log_name: str
) -> tuple[dict[str, Any] | None, str | None]:
    script, why = cadence.precheck_script(root)
    if script is None:
        return None, why
    argv, env = script
    # the run's own name in the suite slots (§6 *Suites at once*): its bound counts from the slot it holds
    sid = f"home:{repo}:{name}:{str(f.get('sha') or '')[:7]}"
    # nobody waits on the home's run: it goes behind a person's for a slot (§6 *Suites at once*, TD-3477)
    env = {**(env if env is not None else os.environ), "CADENCE_SUITE_SID": sid, "CADENCE_SUITE_UNATTENDED": "1"}
    argv, env = ownscope.command([*argv, *args], env)
    d = repo_dir(repo)
    d.mkdir(parents=True, exist_ok=True)
    log_path = d / log_name
    f = {**f, "at": datetime.now(UTC).isoformat(), "pid": None, "started": None, "log": str(log_path), "sid": sid}
    _write(d / f"{name}.json", f)
    with open(log_path, "ab") as out:
        p = subprocess.Popen(
            argv, cwd=str(root), stdout=out, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True, env=env,
        )  # fmt: skip
    f["pid"], f["started"] = p.pid, proc_start(p.pid)
    _procs[p.pid] = p
    _write(d / f"{name}.json", f)
    return f, None


def kill_precheck(root: str | Path, f: dict[str, Any]) -> None:
    """The bound's kill: the run's process group TERM, then KILL after `PRECHECK_GRACE`, only while
    `alive` reads it as the run; then what `precheck.py`'s own cleanup would have removed (§6) — a
    `--pr` run's (`f` carries `pr`) by its prefix, `precheck-<pr>-`."""
    pid, started = f.get("pid"), f.get("started")
    if alive(pid, started):
        with suppress(OSError):
            os.killpg(pid, signal.SIGTERM)
        deadline = time.monotonic() + PRECHECK_GRACE
        while alive(pid, started) and time.monotonic() < deadline:
            time.sleep(0.2)
        # the group's KILL whether or not its leader went on the TERM: a grandchild deaf to it (the
        # suite) outlives a leader that obeyed; the group was read as the run's a grace ago
        with suppress(OSError):
            os.killpg(pid, signal.SIGKILL)
        kill(pid, started)
    pr = f.get("pr")
    drop_precheck_tree(root, str(f.get("sha") or ""), f"precheck-{pr}-" if isinstance(pr, int) else None)


def suite_slot_dir() -> Path:
    """agent-cadence's suite slots (§6 *Suites at once*): `CADENCE_SUITE_DIR`, else its own default."""
    d = os.environ.get("CADENCE_SUITE_DIR")
    return Path(d).expanduser() if d else Path.home() / ".cache" / "agent-cadence" / "suites"


def _slot_records(pattern: str) -> list[dict[str, Any]]:
    """The live records of the slot directory's files matching `pattern` (`slot-*`, `worker-*` or
    `wait-*`): a file whose pid and start time are no live process's, or that cannot be read, is none."""
    out = []
    for p in suite_slot_dir().glob(pattern):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and isinstance(rec.get("pid"), int) and proc_start(rec["pid"]) == rec.get("start"):
            out.append(rec)
    return out


def _named(rec: dict[str, Any], f: dict[str, Any]) -> bool:
    return (bool(f.get("sid")) and rec.get("sid") == f.get("sid")) or rec.get("pid") == f.get("pid")


def bound_state(f: dict[str, Any], now: datetime) -> tuple[str, float]:
    """How a going run stands against its bounds (§6 *Suites at once*): `("held", s)`, holding a slot, this
    machine's or a worker's, for `s` seconds; `("waiting", s)`, waiting for one, `s` since the run's `at`; else
    `("plain", s)`, `s` since its `at` (a run whose precheck takes no slot, or a pin without slots)."""
    since_at = _age(f.get("at"), now) or 0.0
    for rec in _slot_records("slot-*") + _slot_records("worker-*"):
        if _named(rec, f) and isinstance(rec.get("since"), (int, float)):
            return "held", max(0.0, now.timestamp() - rec["since"])
    if any(_named(rec, f) for rec in _slot_records("wait-*")):
        return "waiting", since_at
    return "plain", since_at


def _past_bound(root: str | Path, repo: str, name: str, f: dict[str, Any] | None, now: datetime) -> dict | None:
    """Judge a going run's bounds; returns the file as it now stands (None: dropped, so it runs again).
    Past `PRECHECK_BOUND` holding a slot (or with none to hold) it is killed and its file kept, saying why;
    waiting `SLOT_WAIT_BOUND` for a slot it is killed as no failure and its file dropped."""
    if not (f and f.get("pid") is not None and _going(f)):
        return f
    kind, age = bound_state(f, now)
    if kind == "waiting":
        if age >= SLOT_WAIT_BOUND:
            kill_precheck(root, f)
            log.warning("%s %s: waited %d minutes for a suite slot; ended, to start again", repo, name, age // 60)
            clear(repo, name)
            return None
        return f
    if age >= PRECHECK_BOUND:
        kill_precheck(root, f)
        f["why"] = f"killed at the {int(PRECHECK_BOUND // 60)}-minute bound"
        _write(repo_dir(repo) / f"{name}.json", f)
    return f


def precheck_pr_bound(root: str | Path, repo: str, now: datetime) -> None:
    """The readings' pass judges the sync pass's run's bound as it does main's (§6 *Sync* step 4 *Who
    ends it*), so a run outlives no bound when the sync pass skips the repo: see `_past_bound`."""
    _past_bound(root, repo, "precheck-pr", precheck_pr_run(repo), now)


def precheck_roots() -> list[Path]:
    """Where agent-cadence's precheck makes its clean worktree (its TD-306, this repo's TD-2626): `CADENCE_PRECHECK_DIR`
    in the environment the home starts it with, else `/var/tmp/agent-cadence-<uid>`; then the temp root, where a pin
    before TD-306 made it and where the precheck falls back."""
    first = os.environ.get("CADENCE_PRECHECK_DIR") or f"/var/tmp/agent-cadence-{os.getuid()}"
    return list(dict.fromkeys([Path(first), Path(tempfile.gettempdir())]))


def drop_precheck_tree(root: str | Path, sha: str, prefix: str | None = None) -> None:
    """A killed run's worktree: the `git worktree list --porcelain` entry at `sha` whose path is
    `<precheck root>/<prefix>*/head` (`precheck_roots()`; `precheck-<sha7>-` for a `--commit` run), removed with
    `git worktree remove --force`; any **empty** directory with that prefix removed (a kill between `mkdtemp` and the
    `worktree add` leaves one; a non-empty one the list does not name is a session's own run, left
    alone); then `git worktree prune`."""
    if not SHA_RE.match(sha):
        return
    prefix = prefix or f"precheck-{sha[:7]}-"
    roots = precheck_roots()
    listing, _ = _git(root, "worktree", "list", "--porcelain")
    for entry in (listing or "").split("\n\n"):
        fields = dict(line.split(" ", 1) for line in entry.splitlines() if " " in line)
        path = Path(fields.get("worktree") or "/")
        if (
            fields.get("HEAD") == sha
            and path.name == "head"
            and path.parent.parent in roots
            and path.parent.name.startswith(prefix)
        ):
            _git(root, "worktree", "remove", "--force", str(path))
            if not path.exists():
                with suppress(OSError):
                    path.parent.rmdir()
    for d in (d for r in roots for d in r.glob(f"{prefix}*")):
        with suppress(OSError):
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
    _git(root, "worktree", "prune")


def precheck_on_main(root: str | Path, repo: str, r: dict[str, Any], now: datetime) -> None:  # noqa: C901 — TD-3728
    """The home's own precheck on main's head (design §6 *The precheck on main*, TD-1038), on a pass that
    read the checks: `r` is the reading, with `live`, `tree`, `inflight`, `failed` and `held` read. Where
    the repo sets `precheck` (`r["precheck"]` not None), `auto` on or off: a run past `PRECHECK_BOUND` is
    killed; a status on main's head is the verdict whatever the file says; with none (`absent`), main's
    run on the head reads `pending`, *prechecking <sha7>* while it goes, `unknown`, *precheck on <sha7>
    ended and recorded nothing*, once it has gone, and is never run again on that commit; else one is
    started when live is not main's head, the checkout is on main's head with no tracked file changed
    (`tree` None), (3) holds, no hold stands and neither file shows a run going — where the checkout is the
    one thing in the way, the reading is `unknown`, *precheck waits: <the tree's why>* — the caller holds
    the agent's promote lock. A `pid: null` file is started again while its sha is main's head, dropped once not. Sets
    `prechecking` (the sha) while main's run goes on its head — `suite_wait` True, and the checks `pending`,
    *main waits for a suite slot*, while main's run waits for one, on the head or an older commit (§6 *Suites at
    once*) —
    and `precheck_failed` `{sha, log, tail}` while a failed status stands on main's head. A run that ended on a
    commit that is no longer main's head has its verdict read once (`read_verdict`, TD-2405)."""
    r["prechecking"], r["precheck_failed"], r["suite_wait"] = None, None, False
    pre, sha = r.get("precheck"), r.get("main")
    if pre is None or not sha:
        return
    d = repo_dir(repo)
    was = precheck_run(repo)
    f = _past_bound(root, repo, "precheck", was, now)
    slot_ended = f is None and was is not None  # ended after an hour's wait for a suite slot, to start again
    if f and f.get("pid") is not None and not _going(f) and "exit" not in f:
        f["exit"] = _exits.pop(f.get("pid"), None)  # None: not this home's child, or not seen ending
        f["last"] = (tail(f.get("log"), 1) or [""])[0]
        _write(d / "precheck.json", f)
    if f and f.get("sha") != sha and f.get("pid") is not None and not _going(f) and "verdict" not in f:
        read_verdict(root, repo, f, now)  # before a new run replaces the file (§6 *The newest green commit*)
    if f and f.get("pid") is None and f.get("sha") != sha:
        clear(repo, "precheck")  # a run that never started, on a commit that is no longer main's head
        f = None
    if pre == "failure":
        mine = f if f and f.get("sha") == sha else {}
        r["precheck_failed"] = {"sha": sha, "log": mine.get("log"), "tail": tail(mine.get("log"))}
        return
    if pre != "absent":
        return  # a status on the sha ends it, whatever the file says; `unread` starts nothing
    if f and f.get("sha") == sha and f.get("pid") is not None:
        if _going(f):
            # a run waiting for a suite slot says so in place of *prechecking* (§6 *Suites at once*), so a wait
            # that stands is told with its reason (*A wait that stands is told*)
            r["suite_wait"] = bound_state(f, now)[0] == "waiting"
            what = SUITE_WAIT_WORDS if r["suite_wait"] else f"prechecking {sha[:7]}"
            r["checks"], r["checks_why"], r["prechecking"] = "pending", what, sha
            return
        why = f"precheck on {sha[:7]} ended and recorded nothing"
        if isinstance(f.get("exit"), int):
            why += f" (exit {f['exit']}" + (f": {f['last']}" if f.get("last") else "") + ")"
        elif f.get("why"):
            why += f" ({f['why']})"
        r["checks"], r["checks_why"] = "unknown", why
        return
    if _going(f) and bound_state(f, now)[0] == "waiting":
        # main's own run on an older commit (main moved under it) waits for a suite slot: the reading says so as
        # on the head, so a wait that stands keeps its reason while merges land (§6 *Suites at once*)
        r["checks"], r["checks_why"], r["suite_wait"] = "pending", SUITE_WAIT_WORDS, True
        return
    if _going(f) or _going(precheck_pr_run(repo)):
        return  # one at a time per repo: main's reading stays `unknown`, *no cadence/precheck on <sha7>*
    if r.get("live") == sha or r.get("inflight") or r.get("held"):
        return
    if blocks_of(r.get("failed")) == sha:  # the policy starts nothing at a commit a failure blocks (TD-1554)
        return
    if r.get("tree") is not None:  # the checkout the one thing in the way: a standing wait names it (TD-2314)
        r["checks"], r["checks_why"] = "unknown", f"precheck waits: {r['tree']}"
        return
    try:
        started, why = start_precheck(root, repo, sha)
    except OSError as e:
        started, why = None, f"precheck.py could not be started: {e}"
    if started is None:
        r["checks"], r["checks_why"] = "unknown", why
        return
    # started again after an hour's wait for a slot: it waits still, so the reading says so from this pass on
    r["suite_wait"] = slot_ended
    what = SUITE_WAIT_WORDS if slot_ended else f"prechecking {sha[:7]}"
    r["checks"], r["checks_why"], r["prechecking"] = "pending", what, sha


# -- the newest green commit (design §6 *The newest green commit*, TD-2400, TD-2405) ------------------------
GREEN_RETRY = 3600.0  # an unread or not-yet-shown verdict is read again each pass until this long after the run's `at`


def read_green(repo: str) -> dict[str, Any] | None:
    """`green.json` `{sha, at}`: the newest commit of main the home's own precheck passed, and when that was
    first read."""
    return _read(repo_dir(repo) / "green.json")


def passed(checks: str | None, pre: str | None) -> bool:
    """A commit passed as `green.json` asks: its `precheck` is `success` and the fold is not `failed` (`green`, or
    `pending` while another check still runs beside it — the precheck is the check)."""
    return pre == "success" and checks in ("green", "pending")


def _is_ancestor(root: str | Path, a: str, b: str) -> bool | None:
    """`a` an ancestor of `b` (`git merge-base --is-ancestor`); None when git cannot say."""
    try:
        cp = subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", a, b],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {0: True, 1: False}.get(cp.returncode)


def keep_green(root: str | Path, repo: str, sha: str, now: datetime) -> None:
    """Write `green.json` at `sha` unless the file names `sha` already (so `at` is the first green read) or a
    commit `sha` is an ancestor of (a verdict read late never moves it back); a commit neither side of the file's
    (main's history rewritten) replaces it."""
    old = (read_green(repo) or {}).get("sha")
    if old == sha or (old and _is_ancestor(root, sha, str(old))):
        return
    _write(repo_dir(repo) / "green.json", {"sha": sha, "at": now.isoformat()})


def green_head(root: str | Path, repo: str, r: dict[str, Any], now: datetime) -> None:
    """On a pass that read the checks: main's head read `green` where the repo sets `precheck` — `green.json` kept
    at it, and `verdict` `green` written onto `precheck.json` where that run was on main's head, so it is not read
    again once main moves."""
    sha = r.get("main")
    if r.get("precheck") is None or not sha or r.get("checks") != "green":
        return
    keep_green(root, repo, str(sha), now)
    f = precheck_run(repo)
    if f and f.get("sha") == sha and "verdict" not in f:
        _write(repo_dir(repo) / "precheck.json", {**f, "verdict": "green"})


def read_verdict(root: str | Path, repo: str, f: dict[str, Any], now: datetime) -> None:
    """The verdict of `precheck.json`'s run, ended on a commit that is no longer main's head: its checks read by
    the precheck rule (`rule=True`, `keep=False`), written onto the file as `verdict` — `absent` or `unread` for
    the precheck's own state, else the fold — and `green.json` kept where it passed. Nothing is written where the
    read was never made (`unread`), or found no precheck status after a run whose `exit` is 0 or unknown (its
    status may not show yet): the next pass reads again, until an hour past the run's `at`, when the last read is
    written (`unread` where none was made)."""
    sha = str(f.get("sha") or "")
    if not SHA_RE.match(sha):
        return
    checks, _, _, pre = read_checks(root, sha, keep=False, rule=True)
    verdict = pre if pre in ("absent", "unread") else checks
    retry = pre == "unread" or (pre == "absent" and f.get("exit") in (0, None))
    age = _age(f.get("at"), now)
    if retry and age is not None and age < GREEN_RETRY:  # an `at` that cannot be read: written now
        if pre == "absent" and f.get("read") != "absent":
            _write(repo_dir(repo) / "precheck.json", {**f, "read": "absent"})  # the last read made, for the hour
        return
    if pre == "unread":
        verdict = f.get("read") or "unread"
    _write(repo_dir(repo) / "precheck.json", {**f, "verdict": verdict})
    if passed(checks, pre):
        keep_green(root, repo, sha, now)


def green_of(r: dict[str, Any], g: dict[str, Any] | None) -> dict[str, Any] | None:
    """The reading's `green` `{sha, subject, at, behind}` from `green.json` (`g`): where its commit is in `pending`
    (ahead of live, on main) and is not main's head, main's head's checks do not read `green`, no promote or
    rollback is in flight and no hold stands. `behind` is its place in `pending`, newest first, from 0. None
    otherwise — live or main unread, no `pending`, or the commit not in it (`pending_more` cut the list first)."""
    if not g or not g.get("sha") or not r.get("main") or not r.get("live") or r.get("live_why"):
        return None
    if g["sha"] == r["main"] or r.get("checks") == "green" or r.get("inflight") or r.get("held"):
        return None
    for i, c in enumerate(r.get("pending") or []):
        if isinstance(c, dict) and c.get("sha") == g["sha"]:
            return {"sha": g["sha"], "subject": c.get("subject"), "at": g.get("at"), "behind": i}
    return None


def kept_beside(intent: dict[str, Any] | None, f: dict[str, Any] | None) -> dict[str, Any] | None:
    """A failure that stands beside a run in flight: only beside a green run, and only one whose `blocks` is not
    that run's commit (`start`'s `green`); else None, and the pass clears it."""
    if intent and f and intent.get("green") and blocks_of(f) not in (None, intent.get("sha")):
        return f
    return None


def witness_main(
    root: str | Path,
    repo: str,
    r: dict[str, Any],
    old: dict[str, Any],
    seen: str | None,
    emit: Callable[[str, str, str, datetime], None] | None,
) -> None:
    """The witness log's `precheck-fail` on main (§4.4 *The kinds*, TD-1386): where main's head carries a
    `cadence/precheck` that changed since the last pass (a new head, or another state, id or `updated_at`),
    its status list is read and each red one handed to `emit`, the home's own run's (`precheck.json` on that
    sha) naming the tests its log failed. Kept on the reading as `precheck_seen`; None when the list could
    not be read, so the next pass reads it again. A GitHub checkout's alone."""
    sha = r.get("main")
    r["precheck_seen"] = seen
    if emit is None or not seen or not sha or not reports.GITHUB_ORIGIN.search(str(r.get("origin") or "")):
        return
    if old.get("main") == sha and old.get("precheck_seen") == seen:
        return
    rid = ledgerboard.origin_path(str(r.get("origin") or "")) or ""  # the record's `<repo>` id (§4.4, TD-1390)
    own = precheck_run(repo)
    if not reports.witness_prechecks(root, f"{repo}@main", sha, emit, rid, own=own, timeout=GH_TIMEOUT):
        r["precheck_seen"] = None


# -- one pass over the registry (the home's tick, detached) ---------------------------------------


def _age(at: Any, now: datetime) -> float | None:
    """Seconds since an ISO time, or None when it is not one."""
    t = instant(at)
    return (now - t).total_seconds() if t else None


def settled(moved: Any, now: datetime) -> bool:
    """Main has stood still for `PROMOTE_SETTLE`: a burst of merges is one promote."""
    age = _age(moved, now)
    return age is not None and age >= PROMOTE_SETTLE


def waited(ahead_since: Any, now: datetime) -> bool:
    """Main has been ahead of live for `PROMOTE_MAX_WAIT`, still or not (§6, TD-581): the settle is
    a batching rule, never a hold without limit."""
    age = _age(ahead_since, now)
    return age is not None and age >= PROMOTE_MAX_WAIT


def acts(r: dict[str, Any], now: datetime) -> dict[str, Any] | None:  # noqa: C901 — TD-3728
    """When the home will act on a reading under `auto: true` (§4.5a *Inbox row: promote*, TD-581),
    for the Inbox row, the build chip's hover and `ao promote status`: `{"waiting": "live"}` while
    `check` is not answering, `{"checks": <verdict>}` while they are not green, `{"settles_in": s}`
    — the sooner of the settle's remainder and the cap's — or `{"at": "next tick"}` once either has
    run out. None when `auto` is off, main is not ahead, a run is in flight, or something else the
    policy waits on stands — a hold, or a failure at main's head (the row says that in its own words);
    a failure at an older commit leaves the clock read (TD-1554)."""
    if not r.get("auto") or not r.get("main") or r.get("live") == r.get("main") or r.get("inflight"):
        return None
    if r.get("elsewhere") is not None or r.get("move_wait"):  # another home's, or waiting for one press (§4.4c)
        return None
    if not r.get("live") or r.get("live_why"):
        return {"waiting": "live"}
    if r.get("held"):  # the policy promotes nothing while a hold stands, checks or not
        return None
    if (b := blocks_of(r.get("failed"))) and b == r.get("main"):  # nor at the commit a failure blocks (TD-1554)
        return None
    u = unmet(r)
    if u is not None and u[0] != "checks":
        return None
    if u is not None and r.get("suite_wait"):
        return {"suite_wait": True}  # main's run waits for a suite slot, on its head or an older commit (TD-2590)
    if u is not None and r.get("prechecking") == r.get("main"):
        return {"prechecking": str(r["main"])[:7]}  # the home's own precheck runs on main's head (TD-1038)
    if u is not None:
        return {"checks": str(r.get("checks") or "unknown")}
    left = [
        limit - age
        for limit, at in ((PROMOTE_SETTLE, r.get("moved")), (PROMOTE_MAX_WAIT, r.get("ahead_since")))
        if (age := _age(at, now)) is not None
    ]
    if not left:  # neither clock can be read: `survey` will not act on one it cannot read
        return None
    if min(left) <= 0:
        return {"at": "next tick"}
    return {"settles_in": round(min(left))}


def _excluded(r: dict[str, Any]) -> bool:
    """One of *A wait that stands is told*'s exclusions stands (§6, TD-2314): a run in flight, another home's promote
    or the wait after a move (§4.4c), a hold, a failed precheck on main's head, or a failure whose `blocks` is main's
    head. A failure at an older commit stops nothing and is not one."""
    main = r.get("main")
    pre = r.get("precheck_failed")
    return bool(
        r.get("inflight")
        or r.get("elsewhere") is not None  # another home promotes it, or this one is held back (§4.4c)
        or r.get("move_wait")  # the row already says it, under *Needs you*
        or r.get("held")
        or (main and isinstance(pre, dict) and pre.get("sha") == main)
        or (main and blocks_of(r.get("failed")) == main)
    )


def waiting(r: dict[str, Any]) -> bool:
    """The policy waits on this reading under `auto` and none of the exclusions stands (§6 *A wait that
    stands is told*): main or live unread, or main ahead with a precondition `unmet` names."""
    if not r.get("auto") or _excluded(r):
        return False
    if not r.get("main") or not r.get("live") or r.get("live_why"):
        return True
    return r.get("live") != r["main"] and unmet(r) is not None


def stale_of(r: dict[str, Any], waiting_at: Any, now: datetime) -> dict[str, Any] | None:
    """`stale: {since, why}` once the wait has stood for `PROMOTE_STALE` (§6 *A wait that stands is told*,
    TD-2314), else None. `since` is the later of `ahead_since` and `waiting_at` (`stale.json`'s `waiting`,
    the first `auto` pass that waited); `why` is `unmet`'s text, or *waiting for a live reading — <check's
    reason>* while live is unknown. A function of the reading, as `acts` is: a press's survey calls it too,
    once its `auto` is set, and writes nothing."""
    if not waiting(r) or not waiting_at:
        return None
    since = str(waiting_at)
    if (a := r.get("ahead_since")) and _age(a, now) is not None and _age(a, now) < (_age(since, now) or 0):
        since = str(a)  # the later of the two counts
    age = _age(since, now)
    if age is None or age < PROMOTE_STALE:
        return None
    if (u := unmet(r)) is not None:
        why = u[1]
    elif not r.get("live") or r.get("live_why"):
        why = f"waiting for a live reading — {r.get('live_why') or 'not read'}"
    else:  # `waiting` names an unmet precondition or an unread live; nothing else stands
        return None
    return {"since": since, "why": why}


def stale_words(s: Any, now: datetime) -> str:
    """The row's and `ao promote status`'s words for `stale`: *auto has not promoted for <age> — <why>*."""
    if not isinstance(s, dict):
        return ""
    return f"auto has not promoted for {balance.duration(_age(s.get('since'), now) or 0)} — {s.get('why')}"


def read_stale(repo: str) -> dict[str, Any]:
    """`stale.json` `{since, told_at, woken, waiting}` (§6 *A wait that stands is told*), `{}` when absent."""
    return _read(repo_dir(repo) / "stale.json") or {}


def _tell_stale(repo: str, r: dict[str, Any], now: datetime) -> str | None:
    """The readings' pass's half of *A wait that stands is told* (§6, TD-2314): keep `stale.json`'s
    `waiting` — written on the first `auto` pass that waited, cleared on any pass that does not (an
    exclusion, a run started, live caught up, `auto` off; a write only when the file holds it) — set
    `r["stale"]`, and once per `since` write `{since, told_at, woken}` before the note it returns, so a
    restart of the home does not send it again. `woken` is when the caller drops the row's snooze."""
    f = repo_dir(repo) / "stale.json"
    st = read_stale(repo)
    stamp = now.isoformat()
    if waiting(r):
        if not st.get("waiting"):
            st["waiting"] = stamp
            _write(f, st)
    elif st.get("waiting"):
        st["waiting"] = None
        _write(f, st)
    r["stale"] = stale_of(r, st.get("waiting"), now)
    if not r["stale"] or st.get("since") == r["stale"]["since"]:
        return None
    st.update(since=r["stale"]["since"], told_at=stamp, woken=stamp)
    _write(f, st)
    age = balance.duration(_age(r["stale"]["since"], now) or 0)
    return f"auto promote of `{repo}` has waited {age} — {r['stale']['why']}"


def acts_words(a: Any) -> str:
    """The `acts` reading in the row's words: *settles in m min*, *promotes at the next tick*,
    *checks pending — promotes when green*, *waiting for a live reading*; "" for none."""
    if not isinstance(a, dict):
        return ""
    if isinstance(a.get("settles_in"), int | float):
        return f"settles in {max(1, -(-int(a['settles_in']) // 60))} min"
    if a.get("at"):
        return "promotes at the next tick"
    if a.get("suite_wait"):
        return f"{SUITE_WAIT_WORDS} — promotes when green"
    if a.get("prechecking"):
        return f"prechecking {a['prechecking']} — promotes when green"
    if a.get("checks"):
        return f"checks {a['checks']} — promotes when green"
    if a.get("waiting"):
        return "waiting for a live reading"
    return ""


def note_text(repo: str, intent: dict[str, Any], behind: int | None = None) -> str:
    """The `system` note a concluded run files: *promoted `<repo>` `<sha7>` — n commits*, or for a
    rollback *rolled back `<repo>` to `<sha7>` from `<sha7>` — main is n commits ahead* (§6), for a green
    press's *promoted `<repo>` `<sha7>` — n commits · main is m ahead* (m `behind`, where positive), or for
    the one a failed smoke started *rolled back `<repo>` to `<sha7>`: the smoke failed on `<sha7>` —
    <why>* (§6 *The smoke*)."""
    if intent.get("kind") == "rollback" and intent.get("by") == "smoke":
        frm = str(intent.get("from") or "")[:7]
        line = str(intent.get("why") or "").split(": ", 1)[-1]
        return f"rolled back `{repo}` to `{str(intent.get('sha') or '')[:7]}`: the smoke failed on `{frm}` — {line}"
    again = bool(intent.get("sha")) and intent.get("from") == intent.get("sha")  # a hand install's run (TD-1554)
    if intent.get("kind") == "rollback" and again:
        return f"rolled back `{repo}` to `{str(intent.get('sha') or '')[:7]}` again — tagged"
    if again:
        return f"promoted `{repo}` `{str(intent.get('sha') or '')[:7]}` again — tagged"
    if intent.get("kind") == "rollback":
        frm = str(intent.get("from") or "")[:7] or "an unread live"
        text = f"rolled back `{repo}` to `{str(intent.get('sha') or '')[:7]}` from `{frm}`"
        return text + (
            f" — main is {behind} commit{'' if behind == 1 else 's'} ahead" if isinstance(behind, int) else ""
        )
    n = intent.get("ahead")
    count = f" — {n} commit{'' if n == 1 else 's'}" if isinstance(n, int) else ""
    # a green press's commit is behind main's head (§6 *The newest green commit*, TD-2405)
    more = f" · main is {behind} ahead" if intent.get("green") and isinstance(behind, int) and behind > 0 else ""
    return f"promoted `{repo}` `{str(intent.get('sha') or '')[:7]}`{count}{more}"


def _conclude(
    repo: str, r: dict[str, Any], now: datetime, run: str | None = None
) -> tuple[dict[str, Any] | None, str | None]:
    """The run's outcome, read from `check` and never from its exit code (for this repo the agent
    judging it need not be the one that started it): `(failed or None, note or None)`, clearing
    the intent file whichever way it ended. Still running and inside the bound: `(None, None)`.
    It concludes, or starts the intent's `smoke`, only on a pass whose `check` reads its commit
    **and** whose run has ended (§6 *The smoke*, *When and where*; TD-1041): a `run` may write what
    `check` reads before it restarts what serves. The first reading writes `last.json` (and a
    rollback's hold) once, and `read_at` on the intent; after it a live `check` cannot read waits
    within the bound. `run` is main's head's, for the rollback a failed smoke starts."""
    intent = r["inflight"]
    if intent.get("phase") == "smoke":
        return _judge_smoke(repo, r, intent, now, run)
    pid, sha7 = intent.get("pid"), str(intent.get("sha"))[:7]
    reads = r.get("live") == intent.get("sha") and not r.get("live_why")
    if reads and not intent.get("read_at"):
        _concluded(repo, intent, r.get("main"), now)
        intent["read_at"] = now.isoformat()
        _write(repo_dir(repo) / "inflight.json", intent)
    ended = not alive(pid, intent.get("started"))  # reaped if it was this agent's child: no zombie
    if reads and ended:
        _exits.pop(pid, None)
        if intent.get("smoke"):
            try:
                start_smoke(r["root"], repo, intent)
            except OSError as e:
                return _smoke_failed(repo, r, intent, f"smoke failed on {sha7}: {e}", None, run)
            return None, None
        return None, _passed(repo, r, intent, now=now)
    at = instant(intent.get("at")) or now
    past = (now - at).total_seconds() > PROMOTE_BOUND
    if ended and intent.get("read_at") and r.get("live_why"):  # read once: an unread pass waits for a reading
        if not past:
            return None, None
        why = f"live still unknown after {PROMOTE_BOUND / 60:g} minutes — {r['live_why']}"
        return fail(repo, intent, why, main=r.get("main")), None
    if ended:
        live = r.get("live_why") and f"live unknown — {r['live_why']}" or f"live is {str(r.get('live'))[:7]}"
        return fail(repo, intent, f"the run ended and {live}, not {sha7}", main=r.get("main")), None
    if past:
        kill(pid, intent.get("started"))
        read = f" (live read `{sha7}`)" if intent.get("read_at") else ""
        why = f"still running after {PROMOTE_BOUND / 60:g} minutes: killed{read}"
        return fail(repo, intent, why, main=r.get("main")), None
    return None, None


def _passed(
    repo: str,
    r: dict[str, Any],
    intent: dict[str, Any],
    took: float | None = None,
    told: str = "",
    now: datetime | None = None,
) -> str:
    """A run concluded — on `check`'s reading, or its smoke's pass (`took`, its seconds, and `told`, what
    its last line told beside the pass): `done` written into `last.json` (§6 *The live ref*, TD-1554), a
    plain promote's hold ended, the intent and the smoke's result cleared, and the note."""
    got = last(repo)
    if got and got.get("sha") == intent.get("sha"):
        _write(repo_dir(repo) / "last.json", {**got, "done": (now or datetime.now(UTC)).isoformat()})
    if intent.get("kind") != "rollback":
        clear(repo, "held")
    if intent.get("by") not in ("auto", "smoke"):  # the person's press finished: the wait after a move ends
        end_move(repo, now or datetime.now(UTC))
    clear(repo, "inflight")
    clear(repo, "smoke")
    past = intent.get("kind") == "rollback" or intent.get("green")  # main's commits past it (TD-2405)
    behind = ahead(r["root"], intent.get("sha"), r.get("main")) if past else None
    note = note_text(repo, intent, behind)
    if took is not None:
        return f"{note} · smoke passed in {round(took)} s" + (f"; {told}" if told else "")
    return f"{note} · {intent['smoke_note']}" if intent.get("smoke_note") else note


def _judge_smoke(
    repo: str, r: dict[str, Any], intent: dict[str, Any], now: datetime, run: str | None
) -> tuple[dict[str, Any] | None, str | None]:
    """A smoke in flight: its result in `smoke.json` for the intent's commit, exit 0 a pass,
    `SMOKE_NO_VERDICT` no verdict (*smoke could not judge <sha7>: <why>*, a failure standing with no
    rollback started, whatever the intent's kind, §6 *A smoke that cannot judge*) and any other a
    failure; gone with no result, or past `SMOKE_BOUND` (killed, while the pid is still the smoke), a
    failure. Its why is *smoke failed on <sha7>: <the smoke's last line>*, from `smoke.json`
    where the wrapper kept it, else the log's."""
    sha7 = str(intent.get("sha"))[:7]
    pid, started = intent.get("smoke_pid"), intent.get("smoke_started")

    def result() -> dict[str, Any] | None:
        got = _read(repo_dir(repo) / "smoke.json")
        return got if got and got.get("sha") == intent.get("sha") else None

    res = result()
    if res is None and not alive(pid, started):
        res = result()  # it may have written its result and ended between the two reads
        if res is None:
            _log_line(intent, "the smoke ended with no result written")
            return _smoke_failed(repo, r, intent, f"smoke failed on {sha7}: {_last_line(intent)}", None, run)
    if res is None:
        if (_age(intent.get("smoke_at"), now) or 0.0) <= SMOKE_BOUND:
            return None, None
        kill(pid, started)
        _log_line(intent, f"the smoke was still running after {SMOKE_BOUND / 60:g} minutes: killed")
        return _smoke_failed(repo, r, intent, f"smoke failed on {sha7}: {_last_line(intent)}", None, run)
    alive(pid, started)  # reaped if it was this agent's child
    _exits.pop(pid, None)
    code = res.get("exit")
    if code == 0:
        took = _age(intent.get("smoke_at"), instant(res.get("at")) or now)
        last = _said(intent, res, TOLD_CAP + len(SMOKE_TOLD))  # what it told: a page over budget, a reach refused
        told = last[len(SMOKE_TOLD) :] if last.startswith(SMOKE_TOLD) else ""
        return None, _passed(repo, r, intent, took if took is not None else 0.0, told, now)
    if code == SMOKE_NO_VERDICT:  # no verdict: a failure standing, nothing rolled back (§6, TD-2513)
        line = _said(intent, res)
        if line.lower().startswith(SMOKE_NO_VERDICT_SAID):
            line = line[len(SMOKE_NO_VERDICT_SAID) :].strip()
        clear(repo, "smoke")
        why = f"smoke could not judge {sha7}: {line or f'it exited {code}'}"
        return fail(repo, intent, why, code, r.get("main")), None
    line = _said(intent, res) or f"it exited {code}"
    return _smoke_failed(repo, r, intent, f"smoke failed on {sha7}: {line}", code, run)


def _smoke_failed(
    repo: str, r: dict[str, Any], intent: dict[str, Any], why: str, code: int | None, run: str | None
) -> tuple[dict[str, Any] | None, str | None]:
    """A failed smoke puts back what was live before, at once (§6 *The smoke*): a rollback to the
    intent's `from` with `by: smoke` and the why. Never for a rollback's own smoke, an unread `from`,
    or a `from` that is the commit itself — those stand as a failure, live left where it is; so does
    a rollback that cannot start, with both reasons."""
    clear(repo, "smoke")
    _exits.pop(intent.get("smoke_pid"), None)  # a killed or vanished smoke of ours left its status
    frm, sha = intent.get("from"), intent.get("sha")
    if intent.get("kind") == "rollback" or not frm or frm == sha or not run:
        return fail(repo, intent, why, code, r.get("main")), None
    try:
        start(r["root"], repo, str(frm), run, "smoke", None, "rollback", str(sha), why, r.get("main"))
    except (ValueError, OSError) as e:  # no tree, or the run cannot be spawned in it
        # the promote's own failure, blocking the commit the smoke failed on (its `sha`, the rollback's `from`)
        return fail(repo, intent, f"{why}; its rollback could not start: {e}", code, r.get("main")), None
    return None, None


def _log_line(intent: dict[str, Any], line: str) -> None:
    with suppress(OSError), open(str(intent.get("log")), "a", encoding="utf-8") as out:
        out.write(line + "\n")


def _said(intent: dict[str, Any], res: dict[str, Any] | None, cap: int = 200) -> str:
    """The smoke's own last non-empty line, as its wrapper kept it in `smoke.json`, its first `cap`
    characters, "" when it kept none (the smoke said nothing): whatever else writes to the run's log
    after the smoke cannot stand in for it. A result with no `last` at all (a wrapper before TD-1032)
    falls back to the log's last line."""
    last = (res or {}).get("last")
    if isinstance(last, list):
        return str(last[-1])[:cap] if last else ""
    return _last_line(intent, cap)


def _last_line(intent: dict[str, Any], cap: int = 200) -> str:
    """The smoke's last non-empty line in the run's log, after `── smoke ──`, its first `cap` characters;
    "" when it said nothing."""
    lines = tail(intent.get("log"), 200)
    if SMOKE_MARK in lines:
        lines = lines[len(lines) - lines[::-1].index(SMOKE_MARK) :]
    said = [ln.strip() for ln in lines if ln.strip()]
    return said[-1][:cap] if said else ""


def _concluded(repo: str, intent: dict[str, Any], main: str | None, now: datetime) -> None:
    """What a run that reached its commit leaves, written once, on the first pass whose `check` reads it
    (`read_at`; before the run's end and a smoke):
    `last.json` for every promote, without `done` (the conclusion writes it, `_passed`); a run whose `from`
    is its own commit (a hand install's re-run, a rollback to the live commit) writes as `from` the
    standing `last.json`'s `sha`, or that file's own `from` where the two are equal. A rollback writes the
    hold — not one to the live commit, which keeps one standing as it is — with `by` and `why` when a
    failed smoke started it, and a second one under a hold keeps its `from`: what the person first went
    back from is what the row goes on naming. A plain promote ends the hold when it concludes (`_passed`)."""
    d = repo_dir(repo)
    at = now.isoformat()
    kind = intent.get("kind") or "promote"  # the Repo page's *by rollback* (TD-904)
    frm, again = intent.get("from"), bool(intent.get("sha")) and intent.get("from") == intent.get("sha")
    if again:  # a run of its own commit (§6 *A copy installed by hand*): `--back` keeps the last commit a run put live
        prev = last(repo) or {}
        frm = prev.get("sha") if prev.get("sha") != intent.get("sha") else prev.get("from")
    _write(d / "last.json", {"sha": intent.get("sha"), "from": frm, "at": at, "by": intent.get("by"), "kind": kind})
    if intent.get("kind") == "rollback" and not again:  # a rollback to the live commit writes no hold
        frm = (held(repo) or {}).get("from") or intent.get("from")
        hold = {"sha": intent.get("sha"), "from": frm, "main": main, "at": at}
        if intent.get("by") == "smoke":
            hold |= {"by": "smoke", "why": intent.get("why")}
        _write(d / "held.json", hold)


# ── the live ref: `promote/live` on the repo's origin at the live commit (design §6 *The live ref*, TD-1437) ──
LIVE_TAG = "refs/tags/promote/live"
LIVE_BRANCH = "refs/heads/promote/live"


def live_ref(repo: str) -> str | None:
    """`promotes.<repo>.live_ref`: the sha the home last pushed or adopted as the tag (the push's lease),
    read from its file at every read, never held from the home's start; None when none is stored."""
    try:
        sha = (repo_dir(repo) / "live_ref").read_text(encoding="utf-8").strip().lower()
    except OSError:
        return None
    return sha if SHA_RE.match(sha) else None


def _set_live_ref(repo: str, sha: str | None) -> None:
    f = repo_dir(repo) / "live_ref"
    if sha is None:
        with suppress(FileNotFoundError):
            f.unlink()
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(sha + "\n", encoding="utf-8")
    tmp.replace(f)


def live_ref_noted(repo: str) -> dict[str, str]:
    """`live_ref_noted`: each ref's last note, `{ref: sha}`, at most one line per ref (§6 *The live ref*)."""
    try:
        text = (repo_dir(repo) / "live_ref_noted").read_text(encoding="utf-8")
    except OSError:
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        ref, _, sha = line.strip().partition(" ")
        if ref in (LIVE_TAG, LIVE_BRANCH) and SHA_RE.match(sha.strip()):
            out[ref] = sha.strip()
    return out


def _set_noted(repo: str, noted: dict[str, str]) -> None:
    f = repo_dir(repo) / "live_ref_noted"
    if not noted:
        with suppress(FileNotFoundError):
            f.unlink()
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text("".join(f"{ref} {noted[ref]}\n" for ref in (LIVE_BRANCH, LIVE_TAG) if ref in noted), "utf-8")
    tmp.replace(f)


def branch_note(repo: str) -> str:
    return f"a branch promote/live on {repo} shadows the home's live tag: delete it (`git push origin :{LIVE_BRANCH}`)"


def tag_note(repo: str) -> str:
    return (
        f"the promote/live tag on {repo} was moved by someone else: delete it "
        f"(`git push origin :{LIVE_TAG}`) and the home pushes it again"
    )


def read_live_refs(root: str | Path) -> dict[str, str] | None:
    """The tag and a branch of its name on origin, `{ref: sha}`, by one `git ls-remote --refs` (an annotated
    tag's own object, its peeled `^{}` line left out); None when the read failed — no reading, so nothing
    is found absent."""
    out, why = _git(root, "ls-remote", "--refs", "origin", LIVE_TAG, LIVE_BRANCH)
    if out is None:
        log.warning("promote/live on %s: the read failed — %s", root, why)
        return None
    refs: dict[str, str] = {}
    for line in out.splitlines():
        sha, _, ref = line.strip().partition("\t")
        if ref in (LIVE_TAG, LIVE_BRANCH) and SHA_RE.match(sha.lower()):
            refs[ref] = sha.lower()
    return refs


def _take_given(repo: str, given: str, tag: str | None) -> None:
    """The home just given the shared work (`given`, `shared.json`'s `at`) takes the tag where it stands as its lease,
    once (§4.4c *What is open when the shared work moves*), so no note calls the last home's push someone else's."""
    mark = repo_dir(repo) / "live_ref_given"
    try:
        if mark.read_text(encoding="utf-8").strip() == given:
            return
    except OSError:
        pass
    _set_live_ref(repo, tag)
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(given + "\n", encoding="utf-8")


def keep_live_ref(root: str | Path, repo: str, live: str, given: str | None = None) -> tuple[list[str], bool]:  # noqa: C901 — TD-3728
    """Keep `promote/live` on `root`'s origin at `live`, a commit a run finished at (§6 *The live ref*):
    read the tag and a branch of its name, then act by what is found — `(notes, moved)`, `notes` the
    person's `system` notes, each once per ref and sha it was found at, and `moved` whether a push landed
    or an adoption changed the lease, which makes the repo's gates due for a sweep. A failed read keeps
    the lease and the noted lines; a push refused for its lease, or failing, changes nothing and is
    retried on the next full pass. Called in the pass's thread, under the promote lock, on the home that does the
    repo's shared work alone (§4.4c); `given` is when another gave it that work (`_take_given`)."""
    refs = read_live_refs(root)
    if refs is None:
        return [], False
    if given:
        _take_given(repo, given, refs.get(LIVE_TAG))
    lease, noted = live_ref(repo), live_ref_noted(repo)
    was = dict(noted)
    notes: list[str] = []
    moved = False
    for ref in (LIVE_BRANCH, LIVE_TAG):  # a noted ref not at its noted sha: its line is cleared
        if ref in noted and refs.get(ref) != noted[ref] and not (ref == LIVE_TAG and LIVE_BRANCH in refs):
            del noted[ref]
    branch = refs.get(LIVE_BRANCH)
    tag = refs.get(LIVE_TAG)
    if branch:  # it may shadow the tag: the lease kept, nothing pushed, the tag's line neither read nor cleared
        if noted.get(LIVE_BRANCH) != branch:
            noted[LIVE_BRANCH] = branch
            notes.append(branch_note(repo))
    elif tag == live:
        if lease != live:  # a push that landed before its lease was written, or the tag put here by hand
            _set_live_ref(repo, live)
            moved = True
    elif tag is None or tag == lease:
        target = f"{LIVE_TAG}:{tag or ''}"  # empty: onto the absent tag
        _, why = _git(root, "push", f"--force-with-lease={target}", "origin", f"{live}:{LIVE_TAG}")
        if why:
            log.warning("promote/live on %s: the push to %s failed — %s", repo, live[:7], why)
        else:
            _set_live_ref(repo, live)
            noted.pop(LIVE_TAG, None)  # the push moved the tag
            moved = True
            log.info("promote/live on %s: pushed at %s", repo, live[:7])
    else:  # someone else's: at another commit with no lease, or at neither the lease nor live
        if lease is not None:
            _set_live_ref(repo, None)
        if noted.get(LIVE_TAG) != tag:
            noted[LIVE_TAG] = tag
            notes.append(tag_note(repo))
    if noted != was:
        _set_noted(repo, noted)
    return notes, moved


def _on_main(root: str | Path, live: str, main: str | None) -> bool:
    """Whether `origin/main` (its sha as read, `main`) holds `live`."""
    if not main:
        return False
    if live == main:
        return True
    _, why = _git(root, "merge-base", "--is-ancestor", live, main)
    return not why


def survey(  # noqa: C901 — TD-3728
    roots: list[str],
    prev: dict[str, dict[str, Any]],
    full: bool,
    auto: dict[str, bool],
    now: datetime,
    fetched: dict[str, str] | None = None,
    emit: Callable[[str, str, str, datetime], None] | None = None,
    press: bool = False,
    live_ref_leave: Callable[[str], tuple[bool, str | None]] | None = None,
    promoter: Callable[[str, bool], tuple[str | None, str, bool] | None] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str]], dict[str, str], list[str], list[str]]:
    """One pass, in a thread: every registered checkout whose `.shiftlead.yml` at main's head (TD-2314) carries
    `promote:`, keyed by the repo's name — `(readings, notes, bad, moved, stale_told)`. `full` takes all three
    readings (the reports' cadence); otherwise only `check`, and only for a repo with a run in flight. A run in
    flight is concluded, and under `auto: true` one is started when live ≠ main, the three preconditions hold and
    main has settled or been ahead for `PROMOTE_MAX_WAIT`. `notes` are the *promoted …* lines for the person inbox,
    each `(text, fold key)` (§4.10 *The person inbox sheds its own*, rule 2, TD-2640): `promote:<repo>` for a run's
    outcome, concluded or failed, `promote-branch:<repo>` and `promote-tag:<repo>` for the live ref's,
    `promote-stale:<repo>` for a wait that stands; `bad` names each checkout whose block at main's head could not be
    used, with why. `fetched` holds the pull's fetch of main for each root it fetched this pass (`pulls`), which
    `read_main` reuses. `emit` is the witness log's `precheck-fail` writer (`witness_main`). A full pass, and the
    watch pass that concludes a run, keeps `promote/live` at a live commit a run finished at (`keep_live_ref`, §6
    *The live ref*); `moved` names each root whose push landed or whose adoption changed the lease, which the caller
    makes due for a gate sweep. `stale_told` names each repo whose standing wait was told this pass (§6 *A wait that
    stands is told*, TD-2314), whose row's snooze the caller drops; `press` is a press's survey, which writes
    nothing to `stale.json` and tells nothing. `live_ref_leave` is asked of a root before its live ref is kept:
    whether this home does the repo's shared work (no: the tag is another home's to push), and when it was given it
    (§4.4c); None asks nobody, a home alone. A pass that reads the checks keeps `green.json` (§6 *The newest green
    commit*, TD-2405), and every pass derives the reading's `green` from it. `promoter(root, ask)` is asked of a
    repo with no `each_home` whether this home promotes it (§4.4c *Work that belongs to no team*): `(elsewhere,
    refusal, named)` as `shiftlead.homes.promoter` gives them, by the last reading, or with `ask` over origin's tip
    now, before `auto` starts; None where it could not be asked, and then nothing is started. No `promoter`: a home
    alone."""
    readings: dict[str, dict[str, Any]] = {}
    stale_told: list[str] = []
    notes: list[tuple[str, str]] = []
    bad: dict[str, str] = {}
    moved: list[str] = []
    stamp = now.isoformat()
    for root in roots:
        repo = Path(root).name
        old = prev.get(repo) or {}
        first = not old
        # main first, on a pass that reads it, so the block is main's head's (§6 *The block is main's too*,
        # TD-2314); another pass reads it from `origin/main` as last fetched
        main = read_main(root, (fetched or {}).get(str(root))) if full or first else None
        try:
            b = None if main is not None and not main.get("main") else block(root, (main or {}).get("main"))
        except ValueError as e:
            bad[root] = str(e)
            continue
        if b is None:
            continue
        r: dict[str, Any] = {k: v for k, v in old.items() if k not in ("inflight", "failed", "unmet")}
        r["root"] = str(root)
        r["each_home"] = bool(b.get("each_home"))
        ask_whose = None if r["each_home"] else promoter
        named = False
        if ask_whose is None:
            r["elsewhere"], r["refused"] = None, ""
        elif (got := ask_whose(str(root), False)) is not None:
            r["elsewhere"], r["refused"], named = got
        r["inflight"], r["failed"] = inflight(repo), failed(repo)
        if r["inflight"] and r["failed"] and kept_beside(r["inflight"], r["failed"]) is None:
            clear(repo, "failed")  # a home that died between a start's intent and its clear (TD-1554)
            r["failed"] = None
        if main is not None:
            for k in ("fetch_why", "main_why", "moved"):
                r.pop(k, None)
            r.update(main)
            if r.get("main"):
                _seen.pop(str(root), None)
                r["checks"], why, r["checks_not_run"], r["precheck"] = read_checks(root, r["main"])
                r["checks_why"] = why or None
                r["origin"] = reports.git_origin(root)  # whose account `ci_not_run` groups it under (TD-686)
                witness_main(root, repo, r, old, _seen.pop(str(root), None), emit)
            r["at"] = stamp
        if full or first or r["inflight"]:
            sha, why = read_live(root, b["check"])
            if sha:
                r["live"], r["live_why"] = sha, None
            else:
                r.setdefault("live", None)
                r["live_why"] = why
            blocks = blocks_of(r["failed"])
            if r.get("live") == r.get("main") and not r.get("live_why") and moved_past(root, blocks, r.get("main")):
                clear(repo, "failed")  # installed past the commit it blocked, by hand: nothing left to block (TD-1554)
                r["failed"], blocks = None, None
            r["ahead"] = ahead(root, r.get("live"), r.get("main"))
            r["ahead_since"] = read_ahead_since(root, r.get("live"), r.get("main"), blocks)
            for k in ("live_at", "pending", "pending_more", "promoted"):
                r.pop(k, None)
            r.update(read_since(root, r.get("live"), r.get("main"), repo))
        concluding = bool(r["inflight"])
        if r["inflight"]:
            fl, note = _conclude(repo, r, now, b["run"])
            if note:  # the start already cleared any failure: nothing else clears it (§6 *Promote*, TD-1554)
                notes.append((note, f"promote:{repo}"))
            elif fl:
                notes.append((fail_note(repo, fl), f"promote:{repo}"))  # a failure's note, once, beside its `fail`
            r["failed"] = failed(repo)  # a smoke's rollback that started cleared it; a green run's kept one
            r["inflight"] = inflight(repo)
        r["held"] = held(repo)
        concluding = concluding and not r["inflight"]
        live = r.get("live")
        # the live ref (§6 *The live ref*, TD-1437): only at a commit a run finished at, on `origin/main`, nothing in
        # flight — read before a concluding pass starts the next `auto` run
        if (
            (full or first or concluding)
            and live
            and not r.get("live_why")
            and not r["inflight"]
            and finished(repo, live)
            and _on_main(root, live, r.get("main"))
        ):
            ours, given = live_ref_leave(root) if live_ref_leave is not None else (True, None)
            try:
                told, landed = keep_live_ref(root, repo, live, given) if ours else ([], False)
            except OSError:  # one repo's files, never the pass: the next full pass reads again
                log.exception("promote/live on %s: the lease could not be kept", repo)
                told, landed = [], False
            notes.extend((t, f"promote-{'branch' if t == branch_note(repo) else 'tag'}:{repo}") for t in told)
            if landed:
                moved.append(str(root))
        r["live_ref"] = live_ref(repo)  # a copy for `ao promote status` (§4.7)
        if full or first:  # the checks were read this pass (TD-1038)
            precheck_on_main(root, repo, r, now)
            precheck_pr_bound(root, repo, now)
            green_head(root, repo, r, now)
        r["auto"] = bool(auto.get(repo))
        # a watch pass carries both over from the last full one, and another home may have rolled back since: the
        # wait ends only on what this pass read, main by a fetch that went through (§4.4c)
        fresh = main is not None and not main.get("fetch_why")
        at_main = fresh and bool(r.get("main")) and r.get("live") == r.get("main") and not r.get("live_why")
        ours = not r["each_home"] and r.get("elsewhere") is None
        r["move_wait"] = move_wait(repo, named, at_main, now) if ours else None
        behind = bool(r.get("main")) and r.get("live") != r["main"]
        # `auto` acts only on a live it has read (§6, Paul 2026-09-28): a `check` that is not
        # answering is *unknown*, not behind — even with a last good reading kept beside its why —
        # and the row still offers the person's press
        read = bool(r.get("live")) and not r.get("live_why")
        clock = settled(r.get("moved"), now) or waited(r.get("ahead_since"), now)
        go = r["auto"] and behind and read and unmet(r) is None and clock and r.get("elsewhere") is None
        if go and ask_whose is not None:  # asked as the run is about to begin (§4.4c)
            got = ask_whose(str(root), True)
            if got is not None:
                r["elsewhere"], r["refused"], named = got
            go = got is not None and r["elsewhere"] is None
            if go:
                r["move_wait"] = move_wait(repo, named, False, now)
        if go and not r["move_wait"]:
            try:
                r["inflight"] = start(root, repo, r["main"], None, "auto", r.get("ahead"), frm=r.get("live"))
                r["failed"] = None  # the start cleared it (TD-1554)
            except (ValueError, OSError) as e:  # §6 *A tree that cannot be made*: a failure at main's head
                log.warning("promote of %s at %s failed to start — %s", repo, str(r["main"])[:7], e)
                r["failed"] = fail(repo, {"sha": r["main"], "by": "auto", "log": None}, str(e))
                notes.append((fail_note(repo, r["failed"]), f"promote:{repo}"))
        # a copy installed by hand at main's head, no run finished there (§6 *A copy installed by hand*): its
        # row only while nothing is in flight and no failure or hold stands, whose rows stand in its place
        r["by_hand"] = bool(
            read
            and r.get("main")
            and r.get("live") == r["main"]
            and not (r["inflight"] or r["failed"] or r["held"])
            and not finished(repo, r.get("live"))
        )
        u = unmet(r)
        r["unmet"] = {"name": u[0], "text": u[1]} if u else None
        r["acts"] = acts(r, now)
        r["green"] = green_of(r, read_green(repo))
        r["stale"] = None
        if not press:  # the readings' pass alone keeps `stale.json` and tells (§6 *A wait that stands is told*)
            try:
                if text := _tell_stale(repo, r, now):
                    notes.append((text, f"promote-stale:{repo}"))
                    stale_told.append(repo)
            except OSError:  # one repo's file, never the pass
                log.exception("promote: the standing wait of %s could not be kept", repo)
        if r["failed"]:
            r["failed"] = {**r["failed"], "tail": tail(r["failed"].get("log"))}
        readings[repo] = r
    return readings, notes, bad, moved, stale_told


# ── the pull: the main checkout follows origin (design §6 *Pull*, TD-263) ──────────────────────
PULL_OUTCOMES = ("current", "pulled", "waiting", "refused", "off")


def _git_why(root: str | Path, *args: str) -> tuple[bool, str]:
    """`(True, "")` or `(False, why)` — git's own first line, its `error:`/`fatal:` prefix dropped: a
    refused fast-forward's last line is *Aborting*, its first says what would be overwritten."""
    try:
        cp = subprocess.run([*gitinfo.GIT, "-C", str(root), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"git {args[-1]}: {type(e).__name__}"
    if cp.returncode == 0:
        return True, ""
    lines = [ln.strip() for ln in (cp.stderr or cp.stdout or "").splitlines() if ln.strip()]
    first = re.sub(r"^(error|fatal|hint): ", "", lines[0]) if lines else "git failed"
    return False, first[:200]


def pull(root: str | Path, on: bool, occupant: str | None, now: datetime) -> tuple[dict[str, Any], str | None]:  # noqa: C901 — TD-3728
    """One registered checkout's pull, in a thread: `(reading, fetch_why)`. The reading is `{at,
    outcome, why, from, to, commits, occupant}`, `outcome` one of `PULL_OUTCOMES`; `fetch_why` is
    this pass's fetch of `main` for the promote to reuse — `""` when it went through, None when no
    fetch of `main` was made here. `occupant` is the caller's read of the root (§6 *Pull* (2)):
    None when every session there is at rest, a name when one is mid-turn, `""` when one's state
    cannot be read. Only ever `git fetch` and `git merge --ff-only`: no checkout, reset, rebase or
    stash, and never a push."""
    r: dict[str, Any] = {k: None for k in ("why", "from", "to", "commits", "occupant")}
    r["at"] = now.isoformat()
    if not on:
        return {**r, "outcome": "off"}, None

    def refused(why: str) -> dict[str, Any]:
        return {**r, "outcome": "refused", "why": why}

    from sessionorc import board  # the checkout's default branch and git's busy markers, shared

    default = board.default_branch(Path(root))
    _, fetch_why = _git(root, "fetch", "-q", "origin", default)
    main_fetch = fetch_why if default == "main" else None
    if fetch_why:
        return refused(fetch_why), main_fetch
    head, why = _git(root, "rev-parse", "HEAD")
    to, why2 = _git(root, "rev-parse", f"origin/{default}")
    if head is None or to is None:
        return refused(why or why2), main_fetch
    branch, _ = _git(root, "symbolic-ref", "--short", "-q", "HEAD")
    if branch != default:
        return refused(f"on {branch or 'a detached HEAD'}"), main_fetch
    r["from"], r["to"] = head, to
    if head == to:
        return {**r, "outcome": "current"}, main_fetch
    try:
        under_way = board.busy(Path(root))
    except board.Refused as e:
        return refused(str(e)), main_fetch
    if under_way:
        return refused(f"a git operation under way ({', '.join(under_way)})"), main_fetch
    mine, _ = _git(root, "rev-list", "--count", f"origin/{default}..HEAD")
    if mine and mine != "0":
        n = int(mine)
        return refused(
            f"{n} commit{'' if n == 1 else 's'} of its own, not on origin — the person's to push"
        ), main_fetch
    if occupant is not None:
        return {
            **r,
            "outcome": "waiting",
            "occupant": occupant or None,
            "why": "unreadable" if not occupant else None,
        }, main_fetch
    n, _ = _git(root, "rev-list", "--count", f"HEAD..origin/{default}")
    # `merge.autoStash` off whatever the person's config says: the pull never stashes (§6 *Pull*)
    ok, why = _git_why(root, "-c", "merge.autoStash=false", "merge", "--ff-only", "-q", f"origin/{default}")
    if not ok:
        return refused(why), main_fetch
    return {**r, "outcome": "pulled", "commits": int(n) if n and n.isdigit() else None}, main_fetch


def pulls(
    roots: list[str], on: dict[str, bool], occupants: dict[str, str | None], now: datetime
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """The pull's pass over every registered checkout, `promote:` block or not, in a thread:
    `(readings by repo name, fetched)` — `fetched` maps each root whose `main` this pass fetched to
    that fetch's why (`""` when it went through), for `survey` to reuse. `on` is
    `repos.<repo>.pull` (absent is true); `occupants` is the caller's read of each root."""
    readings: dict[str, dict[str, Any]] = {}
    fetched: dict[str, str] = {}
    for root in roots:
        repo = Path(root).name
        try:
            reading, main_fetch = pull(root, on.get(repo, True), occupants.get(str(root)), now)
        except Exception as e:  # noqa: BLE001 — one checkout never stops the pass over the others
            reading, main_fetch = (
                {"at": now.isoformat(), "outcome": "refused", "why": f"{type(e).__name__}: {e}"[:200]},
                None,
            )
        readings[repo] = reading
        if main_fetch is not None:
            fetched[str(root)] = main_fetch
    return readings, fetched
