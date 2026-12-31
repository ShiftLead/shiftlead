"""The home's sync check (design §6 *Sync: a mechanical sync PR is merged at the home*, TD-681,
TD-685, TD-1015): whether a sync PR (§4.4 *A sync PR is the team's at once*) is a routine bump of the repo's
agent-cadence pin — its pin lines alone moved, to a commit of the same source's default branch that descends
from the old one. A repo that still held a `cadence-sync.lock` was checked by replaying the lock's files; that
road left once no served repo held a lock (TD-1015), and a merge base with no pin is refused.

`check` reads git only — the repo's checkout and the agent-cadence clone the pin names — and is called off the
loop by the pass (TD-685 slice 2), which posts the review evidence, runs the gate and merges. It answers
`{verdict, why, …}`: *mechanical*; *refused* with the first reason that held, worded as §6 words
it; *moved* — the head on origin is not the one asked about, so nothing was checked; or *error* —
the home's own failure (a fetch, git), which is no reading."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from sessionorc import cadence, paths, promote, reports, review_line, yamltext
from sessionorc import held as held_mod
from sessionorc.instants import must
from sessionorc.reports import unprechecked
from sessionorc.workorders import _git as _git_bytes
from sessionorc.workorders import default_branch

LOCK = "docs/cadence-sync.lock"  # agent-cadence's old lock (`sync.sh`), read by the seams and `ao repo add`
log = logging.getLogger("shiftlead.agent")

GIT_TIMEOUT = 60.0
FETCH_TIMEOUT = 120.0
FILE_LINE = re.compile(r"^file:\s+(\S+)\s+([0-9a-f]{64})\s+([0-7]{3,6})\s*$")
PIN = cadence.PIN  # a pinned repo's `[agent-cadence]` table, the one file a routine bump changes (TD-1015)
PIN_TABLES = ("[agent-cadence]", '["agent-cadence"]')
TABLE_LINE = re.compile(r"^\s*\[")
# the pin's `ref` line, its value whatever it holds and its tag comment, as `agent-cadence bump` writes it
REF_LINE = re.compile(r'^\s*ref\s*=\s*"[^"]*"\s*(#.*)?$')


class _Error(Exception):
    """The home's own failure: no reading, never a verdict on the PR."""


class _Moved(Exception):
    """The PR's head is not the one asked about: the pass drops it, and checks the new head next."""


def _git(root: Path | str, *args: str, timeout: float = GIT_TIMEOUT) -> subprocess.CompletedProcess[bytes]:
    try:
        return _git_bytes(Path(root), list(args), timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise _Error(f"git {args[0]}: {type(e).__name__}") from None


def _out(root: Path | str, *args: str, timeout: float = GIT_TIMEOUT) -> str:
    """stdout of a git call that must succeed, else the home's own error."""
    cp = _git(root, *args, timeout=timeout)
    if cp.returncode != 0:
        lines = cp.stderr.decode(errors="replace").strip().splitlines()
        raise _Error(f"git {args[0]}: {lines[-1][:200] if lines else f'exit {cp.returncode}'}")
    return cp.stdout.decode(errors="replace")


def _blob(root: Path | str, rev: str, path: str) -> bytes | None:
    """The bytes of `path` at `rev`, or None where it has none."""
    cp = _git(root, "cat-file", "blob", f"{rev}:{path}")
    return cp.stdout if cp.returncode == 0 else None


def _text(root: Path | str, rev: str, path: str) -> str | None:
    data = _blob(root, rev, path)
    return None if data is None else data.decode(errors="replace")


def parse_lock(text: str | None) -> dict[str, Any] | None:
    """A `cadence-sync.lock` as `{source, commit, files_commit, files: {path: (sha256, mode)}}`, or
    None for no lock."""
    if text is None:
        return None
    out: dict[str, Any] = {"source": "", "commit": "", "files_commit": "", "files": {}}
    for line in text.splitlines():
        if m := FILE_LINE.match(line.strip()):
            out["files"][m[1]] = (m[2], m[3][-3:])
            continue
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("source", "commit", "files_commit"):
            out[key.strip()] = value.strip()
    return out


def _norm_url(url: str) -> str:
    """An origin compared as one repository: scheme, user, `.git` and a trailing slash dropped, the
    ssh form's `host:path` as `host/path`, lower case."""
    u = url.strip().lower().removesuffix("/").removesuffix(".git")
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", u)
    u = re.sub(r"^[^@/]+@", "", u)
    return u.replace(":", "/", 1) if "/" not in u.split(":", 1)[0] else u


def find_clone(source: str, clones: Iterable[Path | str]) -> Path | None:
    """The registry checkout whose `origin` is the lock's `source:`, or None."""
    want = _norm_url(source)
    for c in clones:
        cp = _git(c, "remote", "get-url", "origin")
        if cp.returncode == 0 and _norm_url(cp.stdout.decode().strip()) == want:
            return Path(c)
    return None


def _changes(root: Path | str, base: str, head: str) -> list[tuple[str, str]]:
    """`(status, path)` for every path the PR changes, from `git diff --name-status`, renames as a
    deletion and an addition, never a capped list."""
    out = _out(root, "diff", "--no-renames", "--name-status", "-z", base, head)
    parts = [p for p in out.split("\0") if p]
    return [(parts[i][0], parts[i + 1]) for i in range(0, len(parts) - 1, 2)]


def check(
    root: Path | str,
    number: int,
    head: str,
    branch: str,
    *,
    clones: Iterable[Path | str],
    held: Iterable[str] = (),
) -> dict[str, Any]:
    """Steps 1 and 2 of §6 *Sync* on sync PR `number` at `head` (its `branch` on origin), as one check of a
    bump of the pin (`_check_bump`, TD-1015): `{verdict, why, head}` with, for a mechanical one, `kind: bump`,
    `commit` the new `ref`, `old` the one it moves from and `files` the pin's file. `clones` are the registry's
    checkouts, among which the pin's `source` is found; `held` the globs of the flow that serves the repo. A
    merge base with no pin is refused: the lock's replay left once no served repo held a lock."""
    root = Path(root)
    out: dict[str, Any] = {"head": head}
    try:
        why = _check(root, number, head, branch, list(clones), list(held), out)
    except _Error as e:
        return {**out, "verdict": "error", "why": str(e)}
    except _Moved as e:
        return {**out, "verdict": "moved", "why": str(e)}
    return {**out, "verdict": "refused", "why": why} if why else {**out, "verdict": "mechanical", "why": ""}


def _check(
    root: Path, number: int, head: str, branch: str, clones: list[Path | str], held: list[str], out: dict[str, Any],
) -> str | None:  # fmt: skip
    want = default_branch(root)
    _out(root, "fetch", "-q", "origin", f"refs/heads/{branch}", timeout=FETCH_TIMEOUT)
    if _out(root, "rev-parse", "FETCH_HEAD").strip() != head:
        raise _Moved(f"#{number}'s head moved from {head[:7]}: the PR was not checked")
    _out(root, "fetch", "-q", "origin", want, timeout=FETCH_TIMEOUT)
    base = _out(root, "merge-base", head, f"origin/{want}").strip()
    if (old_pin := pin_at(root, base)) is None:
        return f"no [agent-cadence] pin at the merge base: {PIN} holds none"
    return _check_bump(root, base, head, old_pin, clones, held, out)


def pin_at(root: Path | str, rev: str) -> tuple[str, str] | None:
    """`(source, ref)` of the `[agent-cadence]` table in `docs/cadence.toml` at `rev`, or None where there is
    none or it does not parse. The `ref` is kept as written, so a padded one is no full commit."""
    text = _text(root, rev, PIN)
    try:
        got = tomllib.loads(text).get("agent-cadence") if text is not None else None
    except tomllib.TOMLDecodeError:
        return None
    if not isinstance(got, dict) or not isinstance(got.get("source"), str) or not isinstance(got.get("ref"), str):
        return None
    return got["source"].strip(), got["ref"]


def only_ref_moved(before: str, after: str) -> bool:
    """Whether `after` differs from `before` in the `[agent-cadence]` table's `ref` line alone, its tag comment
    with it (TD-1015): every other line, in number and in bytes, the same."""
    a, b = before.splitlines(), after.splitlines()
    if len(a) != len(b):
        return False
    table = ""
    for x, y in zip(a, b, strict=True):
        if TABLE_LINE.match(x):
            table = x.split("#", 1)[0].strip().replace(" ", "")
        if x != y and not (table in PIN_TABLES and REF_LINE.match(x) and REF_LINE.match(y)):
            return False
    return True


def _check_bump(  # noqa: C901 — TD-3723
    root: Path, base: str, head: str, old: tuple[str, str], clones: list[Path | str], held: list[str],
    out: dict[str, Any],
) -> str | None:  # fmt: skip
    """§6 *Sync* in a repo that pins agent-cadence (TD-1015): the PR is a routine bump — it changes
    `docs/cadence.toml` alone, there the pin's `ref` line alone, under the same `source`, to a full commit on
    that source's default branch that descends from the old `ref`. None when it is, else the first reason."""
    for _, path in _changes(root, base, head):
        if path != PIN:
            return f"not a routine bump: {path} changed"
    new = pin_at(root, head)
    if new is None:
        return f"not a routine bump: {PIN} holds no [agent-cadence] pin"
    if new[0] != old[0]:
        return "the pin's source changed"
    if not only_ref_moved(_text(root, base, PIN) or "", _text(root, head, PIN) or ""):
        return f"not a routine bump: {PIN} changed beyond the pin's ref"
    if new[1] == old[1]:
        return "not a routine bump: the pin's ref did not move"
    clone = find_clone(new[0], clones)
    if clone is None:
        return "no agent-cadence clone to check the pin against"
    dc = default_branch(clone)
    _out(clone, "fetch", "-q", "origin", dc, timeout=FETCH_TIMEOUT)
    ref = new[1]
    full = re.fullmatch(r"[0-9a-f]{40}", ref) and _git(clone, "cat-file", "-e", f"{ref}^{{commit}}").returncode == 0
    if not full or _git(clone, "merge-base", "--is-ancestor", ref, f"origin/{dc}").returncode != 0:
        return f"ref {ref[:7] or '(none)'} is not a full commit on agent-cadence's {dc}"
    if _git(clone, "merge-base", "--is-ancestor", old[1], ref).returncode != 0:
        return f"ref {ref[:7]} does not descend from {old[1][:7]}"
    if any(held_mod.matches(PIN, g) for g in held):
        return f"{PIN} is a held path"
    out.update(kind="bump", commit=ref, old=old[1], files=[PIN])
    return None


# -- the pass (§6 *Sync*, steps 3 to 5; TD-685 slice 2) ---------------------------------------------------

SYNC_TRIES = 3  # passes at one head with no reading before its verdict is *error* (§6 step 4)
SYNC_PRECHECK_WAIT = 86400.0  # seconds a PR waits at one head for its precheck before *refused* (§6 step 4)
GH_TIMEOUT = 30.0
GATE_TIMEOUT = 300.0
SETTLED = ("merged", "refused", "gate", "error")  # a verdict at a head is final for that head; *off* is not
REVIEWER = "sync-check"  # named for what it is, never a model (§6 step 3)
MERGED_BY = "shiftlead-sync"  # step 5's `Merged-by:`, the same policy's second name (§6 *Sync* step 5)
SHA_RUN = re.compile(r"\b[0-9a-f]{7,40}\b")


def settled(entry: dict[str, Any] | None, head: str) -> bool:
    """Whether the pass has a verdict for this head, so it is never checked again."""
    return bool(entry) and entry.get("head") == head and entry.get("verdict") in SETTLED


def candidates(
    prs: list[dict[str, Any]], sync: dict[str, Any], held_by: Any, precheck: bool = False
) -> list[dict[str, Any]]:
    """The open sync PRs the pass takes up (§6 *Sync*): flagged `sync` (§4.4's test), not a draft, not
    conflicting, *green* — or, where the repo sets `precheck`, `unprechecked` — held by no live record
    (`held_by(pr)`), and with no verdict at their head."""
    return [
        pr
        for pr in prs
        if isinstance(pr, dict)
        and pr.get("sync") is True
        and not pr.get("draft")
        and not pr.get("conflicting")
        and (pr.get("checks") == "green" or (precheck and unprechecked(pr)))
        and pr.get("head")
        and not settled(sync.get(str(pr.get("number"))), str(pr["head"]))
        and not held_by(pr)
    ]


def prune(sync: dict[str, Any], prs: list[dict[str, Any]]) -> dict[str, Any]:
    """The kept outcomes, pruned to the open PRs and the newest *merged* one, which the Repos card names
    (§4.5a) and which neither the pass nor the order reads, since both walk the open PRs."""
    open_ = {str(p.get("number")) for p in prs if isinstance(p, dict)}
    merged = [
        (str(e.get("at") or ""), n) for n, e in sync.items() if isinstance(e, dict) and e.get("verdict") == "merged"
    ]
    last = max(merged)[1] if merged else None
    return {n: e for n, e in sync.items() if (n in open_ or n == last) and isinstance(e, dict)}


def decline(pr: dict[str, Any], login: str | None) -> str | None:
    """Why a green sync PR is not the home's to check, or None (§6 *Sync*'s two kinds): `reports.outside` with no
    hand-over, so a sync PR the person handed over is still never the pass's to merge (§4.4, TD-3150)."""
    return reports.outside(pr, login)


def block_body(line: str) -> str:
    """The BLOCK comment for a gate that failed (§6 step 4), with the gate's line."""
    return f"cadence-review: BLOCK · {REVIEWER} · code · 1 findings\n\nThe gate failed: {line}"


def _gh(root: Path | str, args: list[str], timeout: float = GH_TIMEOUT) -> tuple[str | None, str]:
    """`gh <args>` in the checkout: `(None, stdout)`, or `(why, "")` in one line."""
    try:
        cp = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout, cwd=str(root))
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"gh could not be asked: {type(e).__name__}", ""
    if cp.returncode != 0:
        return ((cp.stderr or "").strip().splitlines() or [f"gh {args[0]} failed"])[-1][:200], ""
    return None, cp.stdout or ""


def gh_login(host: str = "") -> str | None:
    """The home's own `gh` login (`gh api user`), the account `sync-all.sh` pushes as, on `host` (github.com where
    none is given); None unread."""
    why, out = _gh(Path.home(), ["api", *(["--hostname", host] if host else []), "user", "--jq", ".login"])
    return out.strip() or None if why is None else None


def login_host(remote: str) -> tuple[str, str]:
    """`(forge, host)`, the one account an origin's PRs are read against: each forge's host has its own login."""
    forge, where = reports.forge_of(remote)
    return forge, where.partition("/")[0]


def home_login(forge: str, host: str) -> str | None:
    """The home's own login on a forge's host (`login_host`): `gh`'s, or on GitLab `glab`'s `username`; None unread."""
    if forge != "gitlab":
        return gh_login(host) if host else gh_login()
    got, why = reports._glab_api(Path.home(), host, "user", GH_TIMEOUT)
    return str(got.get("username") or "") or None if why is None and isinstance(got, dict) else None


def comment(root: Path | str, number: int, body: str) -> str | None:
    """One PR comment through `--body-file`; None when posted, else why not."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as f:
        f.write(body)
        f.flush()
        return _gh(root, ["pr", "comment", str(number), "--body-file", f.name])[0]


def compare_review(root: Path | str, number: int, head: str) -> tuple[str | None, bool]:
    """Whether bump PR `number` carries a review of its compare at `head` (§6 *Sync* step 3 for a bump,
    TD-1015): a `cadence-review:` SHIP or FIXED comment whose reviewer is not `sync-check` and whose body names
    the head (seven characters or more), with no BLOCK after it. `(why, False)` when the comments were not
    read."""
    why, text = _gh(root, ["pr", "view", str(number), "--json", "comments"])
    if why:
        return why, False
    try:
        comments = json.loads(text).get("comments") or []
    except (ValueError, AttributeError):
        return "gh gave no comments", False
    seen = False
    for c in comments if isinstance(comments, list) else []:  # oldest first, as gh gives them
        body = str(c.get("body") or "") if isinstance(c, dict) else ""
        hit = review_line.read(body)
        if hit is None:
            continue
        if hit[0] == "BLOCK":
            seen = False
            continue
        reviewer = hit[1].strip(" ·-").split("·", 1)[0].strip()
        if reviewer.lower() != REVIEWER and any(head.startswith(s) for s in SHA_RUN.findall(body)):
            seen = True
    return None, seen


def merge(
    root: Path | str, number: int, head: str, subject: str | None = None, body_file: Path | str | None = None
) -> str | None:
    """`gh pr merge <n> --squash --match-head-commit <head>` (§6 step 5), with `--subject` and `--body-file`
    where step 5's line composed them, else no body (a pin older than agent-cadence TD-233); None when merged."""
    args = ["pr", "merge", str(number), "--squash", "--match-head-commit", head]
    if subject is not None:
        args += ["--subject", subject]
    if body_file is not None:
        args += ["--body-file", str(body_file)]
    return _gh(root, args, GATE_TIMEOUT)[0]


def mergeable(root: Path | str, number: int) -> str | None:
    """Pull request `number`'s `mergeable` as gh reads it (`CONFLICTING`, `MERGEABLE` or `UNKNOWN`, GitHub still
    computing), upper-cased; None when it was not read."""
    why, out = _gh(root, ["pr", "view", str(number), "--json", "mergeable", "--jq", ".mergeable"])
    return out.strip().upper() or None if why is None else None


def squash_env(env: dict[str, str], merged_by: str = MERGED_BY) -> dict[str, str]:
    """`squash-message`'s environment from the resolver's (§6 *Sync* step 5): the merge is signed `Merged-by:
    <merged_by>`, by default `shiftlead-sync`, and never with a model, since the home runs none — `AGENT_MODEL` and
    `AGENT_MODEL_FILE` are removed."""
    return {**{k: v for k, v in env.items() if k not in ("AGENT_MODEL", "AGENT_MODEL_FILE")}, "AGENT_NAME": merged_by}


def compose(root: Path | str, number: int, gate_dir: Path | str, *, merged_by: str = MERGED_BY) -> str | None:
    """`forge.py squash-message <n> --gate <dir>/gate --out <dir>` through the resolver, in the registry
    checkout, under `GATE_TIMEOUT` (it makes paginated `gh api` reads): None when `<dir>` holds `subject`,
    `body` and `sha`, else why not, in one line."""
    d = Path(gate_dir)
    argv, env = cadence.command(
        root, "run", cadence.FORGE_SCRIPT, cadence.SQUASH_WORD, str(number), "--gate", str(d / "gate"), "--out", str(d)
    )
    try:
        cp = subprocess.run(
            argv, capture_output=True, text=True, timeout=GATE_TIMEOUT, cwd=str(root), env=squash_env(env, merged_by),
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return f"squash-message gave no answer in {GATE_TIMEOUT:.0f}s"
    except OSError as e:
        return f"squash-message could not run: {e.strerror or e}"
    if cp.returncode != 0:
        return ((cp.stderr or "").strip().splitlines() or [f"squash-message exited {cp.returncode}"])[-1][:200]
    return None


def reviewed(root: Path | str, number: int) -> bool | None:
    """Whether a reader has begun on PR `number`: it carries a `cadence-review:` comment, whatever it says; any
    other, the person's among them, does not count. None when the comments were not read."""
    why, text = _gh(root, ["pr", "view", str(number), "--json", "comments"])
    if why:
        return None
    try:
        comments = json.loads(text).get("comments") or []
    except (ValueError, AttributeError):
        return None
    if not isinstance(comments, list):
        return None
    return any(review_line.read(str(c.get("body") or "")) is not None for c in comments if isinstance(c, dict))


def close(root: Path | str, number: int, branch: str) -> str | None:
    """Close PR `number` and delete its `branch` on origin, for a lifts PR written again (§4.4 *What stops it*);
    None when the PR is closed, whether or not the branch went, else why it is not."""
    if why := _gh(root, ["pr", "close", str(number)])[0]:
        return f"not closed: {why}"
    gone = _git(root, "push", "-q", "origin", "--delete", branch, timeout=FETCH_TIMEOUT)
    if gone.returncode != 0:
        log.warning("%s: %s is left on origin after its PR closed", root, branch)
    return None


def held_globs(root: Path | str) -> list[str] | None:
    """The repo's `held:` from its `.shiftlead.yml` (§4.9c *What is the repo's*): what every review stage
    holds, so a sync PR touching one is the team's: the list, or the union of its named sets (§4.9c *What is the repo's:
    `held:`*). No file holds nothing; a file that cannot be read, or a `held:` that is neither
    a list nor a mapping of lists, is None — no reading, never *nothing held*."""
    f = paths.repo_file(root)
    if not f.exists():
        return []
    try:
        doc = yamltext.load(f.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    got = doc.get("held", []) if isinstance(doc, dict) else [] if doc is None else None
    if isinstance(got, dict):
        if not all(isinstance(v, list) for v in got.values()):
            return None
        got = [g for globs in got.values() for g in globs]
    if not isinstance(got, list):
        return None
    return list(dict.fromkeys(str(g) for g in got if isinstance(g, str) and g.strip()))


def _no_reading(entry: dict[str, Any], why: str, at: str) -> dict[str, Any]:
    tries = int(entry.get("tries") or 0) + 1
    return {**entry, "tries": tries, "verdict": "error" if tries >= SYNC_TRIES else "", "why": why, "at": at}


def judge(  # noqa: C901 — TD-3723
    root: Path | str, pr: dict[str, Any], entry: dict[str, Any] | None, clones: Iterable[Path | str], at: str,
    *, gate: Any = None, precheck: bool = False,
) -> dict[str, Any] | None:  # fmt: skip
    """Steps 1 to 4 on one candidate, blocking (called off the loop): the entry to keep, `ready` set on
    one the gate passed — the merge is the caller's, after it reads the holders again — or None for a
    head that moved (nothing written). The home posts no evidence of its own: a mechanical PR is a bump,
    which waits on a review of its compare (TD-1015, TD-1206); no reading counts `tries`, and at
    `SYNC_TRIES` the verdict is *error*. With `precheck` (a PR awaiting its precheck) the gate is not run:
    a mechanical one comes back with `prestart` set, and the start is the caller's, under the promote lock."""
    number, head = int(pr["number"]), str(pr["head"])
    e = dict(entry) if entry and entry.get("head") == head else {"head": head, "tries": 0}
    e.pop("ready", None)
    e.pop("prestart", None)
    held = held_globs(root)
    if held is None:
        return _no_reading(e, "the repo's .shiftlead.yml held: could not be read", at)
    got = check(root, number, head, str(pr.get("branch") or ""), clones=clones, held=held)
    if got["verdict"] == "moved":
        return None
    if got["verdict"] == "error":
        return _no_reading(e, got["why"], at)
    if got["verdict"] == "refused":
        return {**e, "verdict": "refused", "why": got["why"], "at": at}
    why, read = compare_review(root, number, head)
    if why:
        return _no_reading(e, f"the PR's comments could not be read: {why}", at)
    if not read:
        return {**wait_entry(e, head, f"no review of the compare at {head[:7]}", at, "review"), "waits": "review"}
    if e.pop("waits", None):
        e.pop("waiting_since", None)
    if precheck:
        return {**e, "at": at, "prestart": True}
    yes, why = cadence.composes(root)  # step 5's line where the tree composes it (TD-1419)
    if yes is None:
        return _no_reading(e, f"whether the tree composes the squash could not be read: {why}", at)
    gate_dir = Path(tempfile.mkdtemp(prefix="sync-merge-")) if yes else None
    ready = False
    try:
        run = gate or cadence.check
        g = (
            run(root, number, GATE_TIMEOUT)
            if gate_dir is None
            else run(root, number, GATE_TIMEOUT, trailers=gate_dir / "gate")
        )
        if g is None or g.get("verdict") not in ("pass", "fail"):
            return _no_reading(e, "the gate gave no reading", at)
        if g["verdict"] == "fail":
            line = "; ".join(g.get("failed") or []) or "the gate failed"
            if why := comment(root, number, block_body(line)):
                return _no_reading(e, f"the BLOCK comment was not posted: {why}", at)
            return {**e, "verdict": "gate", "why": line, "at": at}
        ready = True
        return {**e, "verdict": "", "why": "", "at": at, "ready": True, "kind": "bump",
                "commit": got.get("commit") or "", "files": len(got.get("files") or []),
                **({"gate_dir": str(gate_dir)} if gate_dir is not None else {})}  # fmt: skip
    finally:
        if gate_dir is not None and not ready:  # handed on only with `ready`: the merge removes it
            shutil.rmtree(gate_dir, ignore_errors=True)


def mark(prs: list[dict[str, Any]], sync: dict[str, Any], auto: bool) -> list[dict[str, Any]]:
    """The open PRs as TD-684's order reads them once the home merges (§6 *Sync*): a sync PR the home
    holds — merged at its head, or green with no verdict at its head while the switch is on — carries
    `sync_home`, and is no order; one with a verdict at its head carries `sync_why`, its order's
    `Context`, and so does one *off* at its head the home does not hold (*sync is off*), and a bump waiting on
    the review of its compare, which is the team's to give (TD-1015). Copies; the
    reading is never changed. A PR the pass left waiting on its precheck at its head (`waiting_since`)
    waits as a green one does."""
    out = []
    for pr in prs:
        if not isinstance(pr, dict) or pr.get("sync") is not True:
            out.append(pr)
            continue
        e = sync.get(str(pr.get("number")))
        head = str(pr.get("head") or "")
        if settled(e, head):
            pr = {**pr, "sync_home": True} if e["verdict"] == "merged" else {**pr, "sync_why": str(e.get("why") or "")}
        elif e and e.get("head") == head and e.get("waits") == "review" and not e.get("verdict"):
            pr = {**pr, "sync_why": str(e.get("why") or "")}  # a bump's review is the team's to give (TD-1015)
        elif (
            auto
            and not pr.get("draft")
            and not pr.get("conflicting")
            and (pr.get("checks") == "green" or (waiting(e, head) and unprechecked(pr)))
        ):
            pr = {**pr, "sync_home": True}  # a PR awaiting its precheck waits as a green one (§4.4, TD-1039)
        elif e and e.get("verdict") == "off" and e.get("head") == head:
            pr = {**pr, "sync_why": str(e.get("why") or "sync is off")}
        out.append(pr)
    return out


# -- step 4's precheck (§6 *Sync* step 4, TD-1039) --------------------------------------------------------


def waiting(entry: dict[str, Any] | None, head: str) -> bool:
    """Whether the pass left this head waiting on its precheck: an entry at it with `waiting_since` and
    no verdict."""
    return bool(entry) and entry.get("head") == head and bool(entry.get("waiting_since")) and not entry.get("verdict")


def checkout_why(root: Path | str) -> str | None:
    """Why the registry checkout cannot run `precheck.py`, which reads the command from the tree it runs
    in: None on `origin/<default>`'s head with a clean tree, else the reason."""
    want = default_branch(Path(root))
    try:
        head = _out(root, "rev-parse", "HEAD").strip()
        tip = _out(root, "rev-parse", f"origin/{want}").strip()
        status = _out(root, "status", "--porcelain")
    except _Error as e:
        return f"the checkout cannot be read: {e}"
    if head != tip:
        return f"the checkout is at {head[:7]}, not origin/{want}'s head {tip[:7]}"
    if status.strip():
        n = len(status.splitlines())
        return f"the checkout has {n} uncommitted change{'' if n == 1 else 's'}"
    return None


def precheck_blocked(root: Path | str, repo: str) -> str | None:
    """Why no precheck can start now — a run of the repo going (main's or a PR's: one at a time), or the
    checkout — or None. Read again under the promote lock just before the start."""
    if promote._going(promote.precheck_run(repo)) or promote._going(promote.precheck_pr_run(repo)):
        return f"a precheck of {repo} is running"
    return checkout_why(root)


def uncounted(repo: str, prs: list[dict[str, Any]], sync: dict[str, Any]) -> bool:
    """Whether `precheck-pr.json` holds a sync PR's run that ended with no status and that the sync pass has yet to
    count (`tend_precheck`): a start now would write over it, and the pass with no reading would be lost. A lifts PR's
    run and a numbering PR's are left out: their own passes count those."""
    f = promote.precheck_pr_run(repo)
    if not f or f.get("pid") is None or f.get("counted") or promote._going(f):
        return False
    n, sha = str(f.get("pr")), str(f.get("sha") or "")
    pr = next((p for p in prs if str(p.get("number")) == n), None)
    if pr is None or str(pr.get("head") or "") != sha:
        return False
    if reports.lifts_of(pr.get("branch")) or pr.get("branch") == reports.NUMBERS_BRANCH:
        return False
    return unprechecked(pr) and not settled(sync.get(n), sha)


def tend_precheck(  # noqa: C901 — TD-3723
    root: Path | str,
    repo: str,
    prs: list[dict[str, Any]],
    sync: dict[str, Any] | None,
    at: str,
    lifts: dict[str, Any] | None = None,
    numbers: dict[str, Any] | None = None,
) -> str | None:
    """The life of `precheck-pr.json`, once a pass under the promote lock, before the candidates (§6 *Sync*
    step 4): a `pid: null` file is dropped, uncounted; a PR no longer open, or a head that moved, kills a
    live run and drops the file; a run gone with no status on its head counts one pass with no reading
    toward `SYNC_TRIES`, once (`counted`), after which a later pass may start a new one; a status on the
    head ends it, whatever the exit. Changes `sync` in place; returns the PR it counted, which this pass
    leaves waiting. The bound is judged first, as the readings' pass judges it. A lifts PR's run counts in its own
    entry of `lifts`, by branch (§4.4 *The home lands it*), and a numbers PR's in `numbers`, by its number (§4.4b
    *How the home lands one it finds open*). The book a caller does not hold is None, and a run that counts there is
    left as it is for the pass that holds it."""
    promote.precheck_pr_bound(root, repo, must(at))
    f = promote.precheck_pr_run(repo)
    if not f:
        return None
    if f.get("pid") is None:
        promote.clear(repo, "precheck-pr")
        return None
    n, sha = str(f.get("pr")), str(f.get("sha") or "")
    pr = next((p for p in prs if isinstance(p, dict) and str(p.get("number")) == n), None)
    if pr is None or str(pr.get("head") or "") != sha:
        promote.kill_precheck(root, f)  # only while its start time matches; the cleanup either way
        promote.clear(repo, "precheck-pr")
        return None
    if promote._going(f):
        return None
    if not unprechecked(pr):
        promote.clear(repo, "precheck-pr")  # its status is the gate's to read
        return None
    book, key = sync, n
    if pr.get("branch") == reports.NUMBERS_BRANCH:
        book = numbers
    elif reports.lifts_of(pr.get("branch")):
        book, key = lifts, str(pr.get("branch"))
        if book is None or (book.get(key) or {}).get("head") != sha:
            return None
    if book is None:
        return None
    if f.get("counted") or settled(book.get(key), sha):
        return None
    e = book.get(key) if (book.get(key) or {}).get("head") == sha else {"head": sha, "tries": 0}
    why = f"precheck on {sha[:7]} ended and recorded nothing" + (f" ({f['why']})" if f.get("why") else "")
    book[key] = {**_no_reading(dict(e), why, at), "waiting_since": e.get("waiting_since") or at}
    if book is lifts:
        book[key]["precheck_why"] = True  # worded only while the head is unprechecked (`workorders.mark_lifts`)
    promote._write(promote.repo_dir(repo) / "precheck-pr.json", {**f, "counted": True})
    return n


def wait_entry(entry: dict[str, Any] | None, head: str, why: str, at: str, what: str = "precheck") -> dict[str, Any]:
    """A pass that waits on the precheck — or, for a bump, on the review of its compare (`what`) — uncounted:
    the entry at `head` with `waiting_since` (set on the first waiting pass, reset by a new head) and the
    wait's reason; at `SYNC_PRECHECK_WAIT` the verdict is *refused*, *<what> waited a day: <the reason>*, and
    the PR the team's."""
    e = dict(entry) if entry and entry.get("head") == head else {"head": head, "tries": 0}
    e.pop("prestart", None)
    since = e.get("waiting_since") or at
    e.update(waiting_since=since, why=why, at=at, verdict=e.get("verdict") or "")
    age = promote._age(since, must(at))
    if age is not None and age >= SYNC_PRECHECK_WAIT:
        e.update(verdict="refused", why=f"{what} waited a day: {why}")
    return e
