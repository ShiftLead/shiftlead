"""What a cut-short write leaves (design §4.4 *A press is an operation*, TD-3205).

A board's, a ledger's or the rank's write (`board._land`) pushes a branch of the home's own, opens a pull request
and squash-merges it at once. A home stopped between the push and the merge leaves the branch and the open pull
request, and nothing else removes them: left open, one could be merged by hand weeks later, landing a write the page
said to look at again. At its start and each hour, in a task of its own, the home looks at its registered repos twice,
`APART` seconds apart by its own monotonic clock (§4.4c *What a cut-short write leaves is swept by every home*): the
open pull requests whose head is a branch a write-back names and whose body is a write-back's, on a tree whose lock is
free when tried without waiting, that stood at both looks, are closed with a comment saying why and their branches
deleted; such a branch with no open pull request is deleted the same way. A write is bounded at 40 seconds, so one that
stood that long is nobody's, whichever home made it; the time in its branch's name, which that machine's clock gave, is
matched as part of the name and compared with nothing. One gone or closed by the close is no failure. Each is said in
the home's log. A repo whose forge cannot be asked is skipped and tried the next hour."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from collections.abc import Callable, Collection, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

from sessionorc import board as board_mod
from sessionorc import board_moved

log = logging.getLogger(__name__)

_Ran = subprocess.CompletedProcess[str] | subprocess.TimeoutExpired | OSError  # what `_run` gives back

EVERY = 3600.0  # seconds between the home's passes; the first is at its start
APART = 120.0  # seconds between a pass's two looks
TIMEOUT = board_mod.GIT_TIMEOUT
PREFIXES = ("board", "queue")  # `_land`'s `prefix`: a board's and a ledger's writes, and the rank's flush
LIST_LIMIT = "1000"
COMMENT = (
    "shiftlead closes this: a board, ledger or rank write-back whose home stopped between its push and its merge. "
    "The write did not land, and the page that pressed it said to look again; merged now, it would land a press "
    "nobody is waiting on (design §4.4 *What a cut-short write leaves*)."
)

# every body `_land` opens a pull request with: these are matched whole, and one that carries words of its own
# (a why, the checks it gated) by its two ends, in `_ENDS`
_BODIES = frozenset(
    b.strip()
    for b in (
        board_mod.PR_BODY,
        board_mod.RANK_BODY,
        board_mod.LIFT_BODY,
        board_mod.ASK_BODY,
        board_mod.ARCHIVE_BODY,
        board_mod.UNAPPLIED_BODY,
        board_mod.DESIGN_AGAIN_BODY,
        board_moved.ANSWER_BODY,  # a moved repo's presses and questions (§4.4b)
        board_moved.DELEGATE_BODY,
        board_moved.DONE_BODY,
        board_moved.DESIGN_BODY,
        board_moved.NEW_BODY,
        board_moved.LEFT_BODY,
        board_moved.ASK_BODY,
    )
)
_ENDS = tuple(
    (head, tail)
    for head, _, tail in (
        board_mod.CLEAR_BODY.partition("{why}"),
        board_mod.ARCHIVE_GATED_BODY.partition("{checks}"),
    )
)


def write_back_body(body: str) -> bool:
    """Whether `body` is one a write-back's pull request is opened with (`board._land`'s `body`)."""
    body = (body or "").strip()
    if body in _BODIES:
        return True
    return any(body.startswith(h) and body.endswith(t) and len(body) > len(h + t) for h, t in _ENDS)


def branch_time(branch: str, repo: str) -> datetime | None:
    """The time in a write-back's branch name, `<board|queue>/<repo>/<UTC %Y%m%d%H%M%S>-<7 hex>` as `_land` makes
    it for the repo named `repo`; None for any other branch."""
    m = re.fullmatch(rf"(?:{'|'.join(PREFIXES)})/{re.escape(repo)}/(\d{{14}})-[0-9a-f]{{7}}", branch or "")
    if m is None:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def _run(cwd: Path, *argv: str) -> _Ran:
    """The command's result; with none, why: the `OSError` that kept it from starting, or its timeout."""
    try:
        return subprocess.run(list(argv), cwd=str(cwd), capture_output=True, text=True, timeout=TIMEOUT, check=False)
    except (subprocess.TimeoutExpired, OSError) as e:
        return e


def _ok(cp: _Ran) -> TypeGuard[subprocess.CompletedProcess[str]]:
    return isinstance(cp, subprocess.CompletedProcess) and cp.returncode == 0


def _why(cp: _Ran, what: str) -> str:
    if isinstance(cp, OSError):
        return f"{what} could not start: {cp}"
    if isinstance(cp, subprocess.TimeoutExpired):
        return f"{what} did not finish within {TIMEOUT:g} s"
    lines = (cp.stderr or cp.stdout or "").strip().splitlines()
    return f"{what}: {lines[-1][:200] if lines else f'exit {cp.returncode}'}"


class _Unasked(Exception):
    """The forge or origin could not be asked: the repo is skipped until the next pass."""


def _branches(root: Path, repo: str) -> list[str]:
    """Origin's branches a write-back of `repo` names."""
    pats = [f"refs/heads/{p}/{repo}/*" for p in PREFIXES]
    cp = _run(root, "git", "ls-remote", "--heads", "origin", *pats)
    if not _ok(cp):
        raise _Unasked(_why(cp, "git ls-remote"))
    out = []
    for line in cp.stdout.splitlines():
        ref = line.split("\t", 1)[-1].strip()
        name = ref.removeprefix("refs/heads/")
        if branch_time(name, repo) is not None:
            out.append(name)
    return out


def _open_prs(root: Path, gh: str) -> list[dict[str, Any]]:
    cp = _run(root, gh, "pr", "list", "--state", "open", "--limit", LIST_LIMIT, "--json", "number,headRefName,body")
    if not _ok(cp):
        raise _Unasked(_why(cp, "gh pr list"))
    try:
        rows = json.loads(cp.stdout or "[]")
    except ValueError:
        raise _Unasked("gh pr list: its answer is not JSON") from None
    if not isinstance(rows, list):
        raise _Unasked("gh pr list: its answer is not a list")
    return [r for r in rows if isinstance(r, dict)]


def _delete(root: Path, branch: str) -> str:
    """Delete origin's `branch`; '' when it went (or was gone already), else why not."""
    cp = _run(root, "git", "push", "-q", "origin", "--delete", branch)
    if _ok(cp):
        return ""
    gone = isinstance(cp, subprocess.CompletedProcess) and "remote ref does not exist" in (cp.stderr or "")
    return "" if gone else _why(cp, "git push --delete")


Left = tuple[str, str, "int | None"]  # what one look finds left: the repo, the branch, and its open pull request


def _left(root: Path, gh: str) -> list[tuple[str, dict[str, Any] | None]]:
    """The write-backs' pull requests (with the branch) and branches with none, as this look finds them."""
    repo = root.name
    branches = _branches(root, repo)
    prs = _open_prs(root, gh)
    by_head: dict[str, list[dict[str, Any]]] = {}
    for pr in prs:
        by_head.setdefault(str(pr.get("headRefName") or ""), []).append(pr)
    todo: list[tuple[str, dict[str, Any] | None]] = []
    for head, its in by_head.items():
        for pr in its:
            if branch_time(head, repo) is not None and write_back_body(str(pr.get("body") or "")):
                todo.append((head, pr))
    todo += [(b, None) for b in branches if b not in by_head]
    return todo


def _closed_elsewhere(root: Path, gh: str, n: str) -> bool:
    """Whether pull request `n` is no longer open, as where another home's sweep closed it first."""
    cp = _run(root, gh, "pr", "view", n, "--json", "state", "-q", ".state")
    return _ok(cp) and cp.stdout.strip() in ("CLOSED", "MERGED")


def _repo(root: Path, gh: str, stood: Collection[Left]) -> list[dict[str, Any]]:
    repo = root.name
    done: list[dict[str, Any]] = []
    todo = [(b, pr) for b, pr in _left(root, gh) if (repo, b, pr and pr["number"]) in stood]
    for branch, pr in todo:
        lock = board_mod.tree_lock(root)
        if not lock.acquire(blocking=False):
            what = f"pull request #{pr['number']}" if pr else f"branch {branch}"
            log.info("cut-short write: %s of %s left alone, its tree's lock is held (a write is under way)", what, repo)
            done.append({"repo": repo, "branch": branch, "pr": pr and pr["number"], "action": "busy"})
            continue
        try:
            if pr is not None:
                n = str(pr["number"])
                cp = _run(root, gh, "pr", "close", n, "--comment", COMMENT)
                if not _ok(cp) and not _closed_elsewhere(root, gh, n):
                    log.warning("cut-short write: pull request #%s of %s not closed (%s)", n, repo, _why(cp, "close"))
                    done.append({"repo": repo, "branch": branch, "pr": pr["number"], "action": "failed"})
                    continue
                why = _delete(root, branch)
                log.info(
                    "cut-short write: closed pull request #%s of %s and %s its branch %s: a write-back a stop of "
                    "the home cut short between its push and its merge",
                    n,
                    repo,
                    "deleted" if not why else f"could not delete ({why})",
                    branch,
                )
                done.append({"repo": repo, "branch": branch, "pr": pr["number"], "action": "closed"})
            else:
                why = _delete(root, branch)
                if why:
                    log.warning("cut-short write: branch %s of %s not deleted (%s)", branch, repo, why)
                    done.append({"repo": repo, "branch": branch, "pr": None, "action": "failed"})
                    continue
                log.info(
                    "cut-short write: deleted branch %s of %s, a write-back's left with no pull request", branch, repo
                )
                done.append({"repo": repo, "branch": branch, "pr": None, "action": "deleted"})
        finally:
            lock.release()
    return done


def _each(roots: Iterable[str | Path], act: Callable[[Path, str], list[Any]]) -> list[Any]:
    """`act` on each repo once, by the name its write-backs' branches and tree carry (`tree_dir`'s `<repo>`), the first
    checkout of that name asked: what it gave, in the repos' order, one `{repo, action: "skipped", why}` for a repo not
    asked."""
    gh = shutil.which("gh")
    out: list[Any] = []
    seen: set[str] = set()
    for r in roots:
        root = Path(r)
        if root.name in seen or not root.is_dir():
            continue
        seen.add(root.name)
        if gh is None:
            log.info("cut-short write: %s skipped until the next pass (gh is not installed)", root.name)
            out.append({"repo": root.name, "action": "skipped", "why": "gh is not installed"})
            continue
        try:
            out += act(root, gh)
        except _Unasked as e:
            log.info("cut-short write: %s skipped until the next pass (%s)", root.name, e)
            out.append({"repo": root.name, "action": "skipped", "why": str(e)})
        except Exception:  # noqa: BLE001 — one repo's fault is a log line, never the pass's
            log.exception("cut-short write: %s failed", root.name)
            out.append({"repo": root.name, "action": "skipped", "why": "failed"})
    return out


def look(roots: Iterable[str | Path]) -> set[Left]:
    """The first look of a pass: what is left now in the registered checkouts `roots`. Writes nothing; never raises."""
    got = _each(roots, lambda root, gh: [(root.name, b, pr and pr["number"]) for b, pr in _left(root, gh)])
    return {row for row in got if isinstance(row, tuple)}


def sweep(roots: Iterable[str | Path], stood: Collection[Left]) -> list[dict]:
    """The second look (design §4.4 *What a cut-short write leaves*): act on what `stood` since the first (`look`).
    Returns what it did, one `{repo, branch, pr, action}` a branch it acted on or left alone for its lock, `action`
    one of `closed`, `deleted`, `busy`, `failed`, and one `skipped` a repo it could not ask. Never raises."""
    return _each(roots, lambda root, gh: _repo(root, gh, stood))


# the real functions, which the test suite's guard replaces (tests/conftest.py)
LOOK = look
SWEEP = sweep
