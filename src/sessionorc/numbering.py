"""Numbers for entries filed without one, in a moved repo (design §4.4b *Giving the number*, TD-3600).

A giver holds a lock on origin, the branch `cadence/numbers`: it fetches, stops where nothing waits or its own
pull request of that branch is open, takes the ids, writes the commit on the default branch as fetched, pushes it
only if the branch is not there (or is a dead giver's, ten minutes old), fetches again, then opens the pull
request. `give` is that, and `verdict` is what the home asks of a head it finds open before it prechecks or merges
it. Both shell out and are called in a thread; the home's passes are `agent_numbers`."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sessionorc import board as board_mod
from sessionorc import gatesweep, gitinfo, reports, workorders
from sessionorc import ledger as ledger_mod
from sessionorc import ledgerboard as lb
from sessionorc.ledgerboard import ledger as lb_ledger

BRANCH = reports.NUMBERS_BRANCH
REF = f"refs/heads/{BRANCH}"
DEAD_AFTER = 600.0  # a branch with no open PR holds the lock until its commit is this old
TITLE_MAX = 256  # the forge's bound on a pull request's title, which is the commit's subject
TOOL = "shiftlead"

# `reserve(count)`: that many ids from the home's counter, `[(id, its take's nonce or None)]`
Reserve = Callable[[int], list[tuple[str, str | None]]]


@dataclass(frozen=True)
class Given:
    """The pull request a give opened: its number, its head and its line for the log."""

    pr: int
    head: str
    line: str


def _git(root: Path | str, *args: str, ident: list[str] | None = None) -> str:
    """`git <args>` in `root`, its stdout; SweepError in git's own words."""
    cp = gatesweep._git(root, *args, ident=ident)
    if cp.returncode != 0:
        raise gatesweep.SweepError(gatesweep._words(cp, f"git {args[0]}"))
    return cp.stdout


def _listed(root: Path | str, *args: str) -> list[str]:
    """The NUL-separated fields of a `git <args>` that was given `-z`: a path comes as it is, never quoted, and a
    byte that is no UTF-8 is kept (surrogateescape)."""
    cp = subprocess.run(
        [*gitinfo.GIT, "-C", str(root), *args], capture_output=True, timeout=gatesweep.GIT_TIMEOUT, check=False
    )
    if cp.returncode != 0:
        words = cp.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise gatesweep.SweepError(f"git {args[0]}: {words[-1][:200] if words else f'exit {cp.returncode}'}")
    return [f for f in cp.stdout.decode("utf-8", errors="surrogateescape").split("\0") if f]


def waiting(root: Path | str, ref: str) -> list[str]:
    """The files of `unnumbered/` at `ref` that can be given a number, by name without `.md`, in name order: none
    where the ledger there has not moved. A file `unnumbered_problem()` faults is left where it is, as `load()`
    leaves it out."""
    readme = gatesweep._show(root, ref, f"{gatesweep.LEDGER}/{lb.LEDGER_README}")
    if readme is None or not ledger_mod.is_moved(readme):
        return []
    under = f"{gatesweep.LEDGER}/{lb.UNNUMBERED_DIR}/"
    out = []
    for path in sorted(_listed(root, "ls-tree", "-r", "-z", "--name-only", ref, "--", under)):
        name = path.removeprefix(under)
        if not lb_ledger.UNNUMBERED_FILE_RE.fullmatch(name):
            continue
        text = gatesweep._show(root, ref, path)
        if text is not None and lb.unnumbered_problem(text) is None:
            out.append(name.removesuffix(".md"))
    return out


def subject(gives: list[tuple[str, str]]) -> str:
    """The commit's subject for `[(id, stem)]`, the one the verdict reads."""
    return lb.person_subject(TOOL, "number", [f"{tid}={stem}" for tid, stem in gives])


def fits(stems: list[str]) -> list[str]:
    """As many of `stems` as one title holds, taken in order: the id is allowed nine digits."""
    out: list[str] = []
    for stem in stems:
        if out and len(subject([("TD-999999999", s) for s in [*out, stem]])) > TITLE_MAX:
            break
        out.append(stem)
    return out


def open_pr(root: Path | str) -> int | None:
    """The number of this repo's own open pull request from `cadence/numbers`, whoever opened it; a fork's branch of
    that name is not this one. None where there is none."""
    cp = gatesweep._gh(root, "pr", "list", "--state", "open", "--head", BRANCH, "--json", "number,isCrossRepository")
    if cp.returncode != 0:
        raise gatesweep.SweepError(gatesweep._words(cp, "gh pr list"))
    try:
        rows = json.loads(cp.stdout or "[]")
        return next((int(r["number"]) for r in rows if not r.get("isCrossRepository")), None)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise gatesweep.SweepError("gh pr list: output is not its --json") from None


def drop_branch(root: Path | str, head: str) -> str | None:
    """Delete `cadence/numbers` on origin while it still holds `head`; None, or why it is still there."""
    cp = gatesweep._git(root, "push", "-q", f"--force-with-lease={REF}:{head}", "origin", f":{REF}")
    return None if cp.returncode == 0 else gatesweep._words(cp, f"git push --delete {BRANCH}")


def _lock_holder(root: Path | str, now: float) -> str | None:
    """What a push of the lock may name as there: `""` where origin has no such branch, the commit of one left by a
    dead giver, or None where its commit is younger than `DEAD_AFTER`."""
    listed = _git(root, "ls-remote", "origin", REF).split()
    if not listed:
        return ""
    sha = listed[0]
    _git(root, "fetch", "-q", "--no-tags", "origin", REF)
    made = int(_git(root, "show", "-s", "--format=%ct", sha).strip())
    return sha if now - made >= DEAD_AFTER else None


def give(root: Path | str, reserve: Reserve, *, now: float | None = None) -> Given | None:  # noqa: C901 — TD-3722
    """Give numbers to the files waiting on `root`'s default branch, in one pull request (the four steps). None where
    there is nothing to give or another giver has the lock; SweepError where a step could not be made."""
    fetched = workorders.fetch_origin(root)
    if not fetched.ok:
        raise gatesweep.SweepError(f"origin could not be fetched: {fetched.why}")
    want = f"origin/{fetched.branch}"
    stems = waiting(root, want)
    if not stems or open_pr(root) is not None:
        return None
    held = _lock_holder(root, time.time() if now is None else now)
    if held is None:
        return None
    batch = fits(stems)
    takes = reserve(len(batch))
    if len(takes) != len(batch):
        raise gatesweep.SweepError(f"{len(batch)} ids were asked for and {len(takes)} given")
    with gatesweep.Tree(root, want) as tree:
        try:
            led = lb_ledger.Ledger.open(str(tree / gatesweep.LEDGER))
            gives = [(f"{stem}.md", tid, take) for stem, (tid, take) in zip(batch, takes, strict=True)]
            resolve = ledger_mod.Registry([str(root)])
            with lb_ledger.prefixed(lb_ledger._names(led)):
                plan = lb_ledger.plan_number(led, gives, resolve=resolve)
            lb_ledger.apply(plan)
        except (lb.Refused, lb_ledger.Unusable, ValueError, OSError) as e:
            raise gatesweep.SweepError(f"the numbers could not be written: {e}") from None
        numbered = [(n["id"], Path(n["file"]).stem) for n in plan.info["numbered"]]
        if not numbered:
            return None
        title = subject(numbered)
        ident = []
        for key in ("user.name", "user.email"):
            if v := gatesweep._git(root, "config", key).stdout.strip():
                ident += ["-c", f"{key}={v}"]
        _git(tree, "add", "-A", "--", gatesweep.LEDGER)
        _git(tree, "commit", "-q", "-m", title, ident=ident)
        head = _git(tree, "rev-parse", "HEAD").strip()
        pushed = gatesweep._git(tree, "push", "-q", f"--force-with-lease={REF}:{held}", "origin", f"HEAD:{REF}")
        if pushed.returncode != 0:
            return None  # another giver has it: the ids go unused
        try:
            again = workorders.fetch_origin(root, fetched.branch)
            if not again.ok:
                raise gatesweep.SweepError(f"origin could not be fetched: {again.why}")
            left = set(waiting(root, want))
            if any(stem not in left for _, stem in numbered):  # a pull request merged in between
                if why := drop_branch(root, head):
                    raise gatesweep.SweepError(why)
                return None
            # the home's own status, before the pull request: the function `board._land` writes it with
            board_mod._own_status(Path(root), tree, want, head, board_mod._Clock())
            body = "\n".join(
                [
                    "Numbers for entries filed without one (design §4.4b *Giving the number*, TD-3600).",
                    "",
                    *[f"- {tid}: {lb.UNNUMBERED_DIR}/{stem}.md" for tid, stem in numbered],
                ]
            )
            cp = gatesweep._gh(
                tree, "pr", "create", "--base", fetched.branch, "--head", BRANCH, "--title", title, "--body", body
            )
            if cp.returncode != 0:
                raise gatesweep.SweepError(gatesweep._words(cp, "gh pr create"))
            url = (cp.stdout.strip().splitlines() or [""])[-1]
            number = int(url.rstrip("/").rsplit("/", 1)[-1])
        except (gatesweep.SweepError, OSError, subprocess.SubprocessError, ValueError) as e:
            why = drop_branch(root, head)
            raise gatesweep.SweepError(f"{e}" + (f"; {why}" if why else f"; {BRANCH} deleted again")) from None
    return Given(number, head, f"numbers: opened {url} — {', '.join(tid for tid, _ in numbered)}")


def _files(root: Path | str, ref: str, paths: list[str]) -> dict[str, str]:
    """`paths` at `ref` as `{path: text}`, by one `git cat-file --batch`: the absent ones left out, and any whose
    name holds a line break, which that command's input cannot say."""
    paths = [p for p in paths if "\n" not in p and "\r" not in p]
    cp = subprocess.run(
        [*gitinfo.GIT, "-C", str(root), "cat-file", "--batch"],
        input="".join(f"{ref}:{p}\n" for p in paths).encode("utf-8", errors="surrogateescape"),
        capture_output=True,
        timeout=gatesweep.GIT_TIMEOUT,
        check=True,
    )
    out, data, at = {}, cp.stdout, 0
    for path in paths:
        end = data.index(b"\n", at)
        meta, at = data[at:end].split(), end + 1
        if meta[-1] == b"missing":
            continue
        size = int(meta[-1])
        out[path] = data[at : at + size].decode("utf-8", errors="surrogateescape")
        at += size + 1
    return out


def _changes(root: Path | str, base: str, head: str) -> list[tuple[str, str, str]]:
    """`(old mode, new mode, path)` for every path that differs, a rename as a deletion and an addition, gitlinks
    included whatever the repo's own settings ignore."""
    out = _listed(root, "diff", "--raw", "-z", "--no-renames", "--ignore-submodules=none", base, head)
    rows = zip(out[::2], out[1::2], strict=True)
    return [(meta.split()[0].lstrip(":"), meta.split()[1], path) for meta, path in rows]


def verdict(root: Path | str, head: str, want: str, created: str | None) -> tuple[bool | None, str]:
    """The two things the home asks of a head it finds open (§4.4b *How the home lands one it finds open*): that its
    commit's subject names the `number` write, and that the one verdict passes it. The verdict compares texts, so it
    is asked only of a change that is all ordinary files (mode 100644 on each side) it can be shown; any other fails
    it. `(True, "")`, `(False, which failed)`, or `(None, why)` where the head could not be read."""
    try:
        if gatesweep._git(root, "cat-file", "-e", f"{head}^{{commit}}").returncode != 0:
            _git(root, "fetch", "-q", "--no-tags", "origin", REF)
        title = _git(root, "show", "-s", "--format=%s", head).strip()
        parts = lb.person_subject_parts(title)
        if parts is None or parts["action"] != "number":
            return False, "its commit's subject does not name a number write"
        base = _git(root, "merge-base", want, head).strip()
        changes = _changes(root, base, head)
        changed = [path for _, _, path in changes]
        trees = []
        for ref in (base, head):
            listed = _listed(root, "ls-tree", "-r", "-z", "--name-only", ref, "--", f"{gatesweep.LEDGER}/")
            trees.append(_files(root, ref, sorted({*listed, *changed})))
        for old, new, path in changes:
            if {old, new} - {"000000", "100644"} or not any(path in t for t in trees):
                return False, f"the verdict does not pass it: {path!r} is not an ordinary file it can read"
        got = lb_ledger.person_pr_verdict(
            *trees, title, (created or "")[:10] or None, resolve=ledger_mod.Registry([str(root)])
        )
    except (gatesweep.SweepError, lb.Refused, OSError, ValueError, subprocess.SubprocessError) as e:
        return None, f"the head could not be judged: {e}"
    if got["carve_out"]:
        return True, ""
    why = "the verdict does not pass it: " + "; ".join(t for _, t in got["review"])
    return False, why.encode("utf-8", errors="backslashreplace").decode()  # it goes into the reading, as JSON
