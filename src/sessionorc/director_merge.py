"""The director's `merge` delegation (design §4.9b *Acting by delegation*, *How the person sees the acts*, §4.4 *The
director's ready fields*, §4.7 `ao pr show` and `ao pr merge`, TD-1936): the merge line's bound in a repo
(`director.merge_paths` read against its own globs), a pull request's review evidence and precheck word, the live read
of one pull request from the forge, whether it waits on the person's merge, and the merge itself, run by the host agent
in a tree of its own. Pure functions and blocking reads; the host agent's tick and RPCs call them, in a thread where
they block, and nothing here writes a record.
"""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import tempfile
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sessionorc import cadence, entryid, held, paths, reports, review_line, sync, workorders
from sessionorc import ledgerboard as lb
from sessionorc.instants import instant
from sessionorc.models import is_live

# what states or steers behaviour, taken out of a repo's docs globs under `merge_paths: docs` (§4.9b, §5): the design
# and its index, the briefs, the decisions, the files every session reads as its instructions and the memory sessions
# load as guidance — the repo's `held:` globs beside them
NOT_DOCS = (
    "docs/design.md",
    "docs/design/**",
    "docs/briefs/**",
    "docs/decisions/**",
    "**/AGENTS.md",
    "**/CLAUDE.md",
    "**/GEMINI.md",
    "docs/claude-memory/**",
)
# a PR of this many files or more is never ready (§4.4 *The director's ready fields*: what one read lists)
MANY_FILES = 100
DIFF_CUT = 200_000  # `ao pr show`'s diff is cut here, `truncated: true` (§4.7)
DIFF_TOO_LARGE = "too_large"  # in the forge's refusal of a diff past its limits, 300 files or 20,000 lines
PASSED = ("SHIP", "FIXED")  # the review evidence a ready PR carries (§4.9b *Acting by delegation*)
GH_TIMEOUT = 30.0
_LEDGER_FILE = re.compile(r"(?:^|/)(?:archive/)?" + entryid.FILE_RE.pattern + "$")

# the refusals `ao pr merge` names (§4.7), in the order they are read
NOT_DIRECTOR = "not the director: ao pr merge is the director seat's alone (design §4.9b *Acting by delegation*)"
NOT_DELEGATED = "merge not delegated: the Director card's delegate has no merge (design §4.9b *Acting by delegation*)"
NOT_WAITING = "not waiting on your merge: neither an interactive session's PR nor a filing PR nobody holds (§4.9b)"
NOT_READY = "not ready"
HEAD_MOVED = "head moved: {head}"
GATE_FAIL = "gate: FAIL {rows}"
OUTSIDE = "outside merge paths: {file}"
FORK = "a fork's PR (design §4.4 *A fork's PR is no work order*)"
ANOTHERS = "another login's PR (design §4.4 *Another login's PR is no work order either*)"
HELD_BY = "held by {who}"
NO_PIN = "no agent-cadence pin"
NOT_GITHUB = "not a GitHub repo"
NO_CHECKOUT = "no checkout on this host"
OWN_PR = "the director's own PR"
UNKNOWN_REPO = "unknown repo"


# -- the bound: `director.merge_paths` in one repo -----------------------------------------------------------------


@dataclass(frozen=True)
class Bound:
    """What `merge` may merge in one repo: a file passes when an `include` glob names it and no `exclude` glob does.
    `docs` marks the include globs as the repo's `[precheck-paths]` ones, matched as its precheck matches them
    (`fnmatch`, a `*` crossing `/`); a person's own globs, and every exclude, are matched as `held:` is."""

    include: tuple[str, ...]
    exclude: tuple[str, ...]
    docs: bool

    def covers(self, path: str) -> bool:
        p = path.lstrip("/")
        hit = (
            any(fnmatch.fnmatchcase(p, g) for g in self.include)
            if self.docs
            else any(held.matches(p, g) for g in self.include)
        )
        return hit and not any(held.matches(p, g) for g in self.exclude)

    def outside(self, files: Iterable[str]) -> str | None:
        """The first of `files` the bound does not cover, else None (an empty list passes nothing: no file)."""
        files = list(files)
        if not files:
            return "(no files)"
        return next((f for f in files if not self.covers(f)), None)

    @classmethod
    def of(cls, d: Mapping[str, Any]) -> Bound:
        """The bound as `as_dict` kept it in a reading."""
        return cls(tuple(d.get("include") or ()), tuple(d.get("exclude") or ()), bool(d.get("docs")))

    def as_dict(self) -> dict[str, Any]:
        return {"include": list(self.include), "exclude": list(self.exclude), "docs": self.docs}


def docs_globs(root: Path | str) -> list[str] | str:
    """The repo's docs globs: every glob of its `docs/cadence.toml`'s `[precheck-paths]` keys, in order, each once —
    none where the file or the table is absent; why, where the file cannot be read."""
    f = Path(root) / "docs" / "cadence.toml"
    if not f.exists():
        return []
    try:
        doc = tomllib.loads(f.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        return f"docs/cadence.toml could not be read: {e}"
    table = doc.get("precheck-paths")
    if not isinstance(table, dict):
        return []
    return list(dict.fromkeys(g for key in table for g in str(key).split() if g))


def bound(root: Path | str, setting: Any) -> Bound | str:
    """`director.merge_paths` read in one repo (§5, §4.9b): `docs` is its docs globs less `NOT_DOCS` and its `held:`;
    a list of globs is the bound itself less its `held:`. Why not, where a file it needs cannot be read."""
    held_globs = sync.held_globs(root)
    if held_globs is None:
        return "the repo's .shiftlead.yml held: could not be read"
    if setting in (None, "docs"):
        got = docs_globs(root)
        if isinstance(got, str):
            return got
        return Bound(tuple(got), (*NOT_DOCS, *held_globs), True)
    return Bound(tuple(str(g) for g in setting), tuple(held_globs), False)


# -- what the forge says of one PR ----------------------------------------------------------------------------------


def evidence(bodies: Iterable[str]) -> str | None:
    """The verdict of the last `cadence-review:` line of the newest comment that has one (`bodies` oldest first, as gh
    gives them), whatever head it was posted at — `SHIP`, `FIXED` or `BLOCK`, read as the gate reads it
    (`review_line`, TD-3423) — else None."""
    word = None
    for body in bodies:
        if hit := review_line.read(body):
            word = hit[0]
    return word


def precheck_green(rollup: Any) -> bool:
    """The head's `cadence/precheck` status reads success."""
    return any(
        isinstance(c, dict)
        and c.get("context") == reports.PRECHECK_CONTEXT
        and str(c.get("state") or "").upper() == "SUCCESS"
        for c in rollup or []
    )


def precheck_word(rollup: Any) -> str | None:
    """The head's `cadence/precheck` state, lower-cased (`success`, `failure`, `pending`, …), else None."""
    for c in rollup if isinstance(rollup, list) else []:
        if isinstance(c, dict) and c.get("context") == reports.PRECHECK_CONTEXT:
            return str(c.get("state") or "").lower() or None
    return None


def ready(
    precheck: Any, evidence_word: str | None, files: list[str] | None, held_globs: Iterable[str], reader_pass: bool
) -> bool:
    """Ready (§4.4 *The director's ready fields*): the precheck green, the evidence `SHIP` or `FIXED`, fewer than
    `MANY_FILES` files read, and, where the repo's `held:` globs name one of them, the reader's pass at the head."""
    if precheck not in (True, "success") or evidence_word not in PASSED or files is None:
        return False
    if len(files) >= MANY_FILES:
        return False
    return not held.match(files, held_globs) or bool(reader_pass)


def reader_pass(reads: Any, head_seen: Any) -> bool:
    """A held PR's reader's pass at its head (§4.9b *Acting by delegation*, TD-1936): the newest of its reads by a seat
    (`pr_orders.reads`, never the person's copy) is answered with the verdict `pass`, asked once the reading saw the
    head it stands at (`head_seen`), so a pass on an earlier head is none."""
    got = [x for x in reads or [] if isinstance(x, dict) and x.get("to") != "person"]
    if not got:
        return False
    last = max(got, key=lambda x: str(x.get("at") or ""))
    if last.get("state") != "answered" or str(last.get("verdict") or "").lower() != "pass":
        return False
    if not head_seen:
        return True
    a, b = instant(last.get("at")), instant(head_seen)
    return a is not None and b is not None and a >= b


def slug(remote: str) -> str | None:
    """`gh -R`'s `[HOST/]OWNER/REPO` for a GitHub origin (github.com's host left out), else None."""
    key = lb.origin_key(remote) if remote else None
    if not key:
        return None
    host, _, path = key.partition("/")
    return path if host in ("github.com", "") else key


def _gh(args: list[str], cwd: str | None, timeout: float) -> tuple[str | None, str]:
    try:
        cp = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"gh could not be asked: {type(e).__name__}", ""
    if cp.returncode != 0:
        return ((cp.stderr or "").strip().splitlines() or [f"gh {args[0]} failed"])[-1][:200], ""
    return None, cp.stdout or ""


def _api_path(repo: str | None, rest: str) -> tuple[list[str], str]:
    """`gh api`'s host flag and path for `repo` (`slug`'s), or the checkout's own `{owner}/{repo}` where None."""
    if repo is None:
        return [], f"repos/{{owner}}/{{repo}}/{rest}"
    parts = repo.split("/")
    if len(parts) > 2:
        return ["--hostname", parts[0]], f"repos/{'/'.join(parts[1:])}/{rest}"
    return [], f"repos/{repo}/{rest}"


def comment_bodies(
    n: int, repo: str | None = None, cwd: str | None = None, timeout: float = GH_TIMEOUT
) -> list[str] | str:
    """Every comment of PR `n`, paged whole (`gh api --paginate`), oldest first, or why not."""
    host, path = _api_path(repo, f"issues/{n}/comments?per_page=100")
    why, out = _gh(["api", *host, path, "--paginate", "--jq", ".[].body | @json"], cwd, timeout)
    if why:
        return why
    bodies: list[str] = []
    for line in out.splitlines():
        try:
            bodies.append(str(json.loads(line)))
        except json.JSONDecodeError:
            continue
    return bodies


def pr_files(n: int, repo: str | None = None, cwd: str | None = None, timeout: float = GH_TIMEOUT) -> list[str] | str:
    """Every file PR `n` changes, paged whole, a renamed file's old name beside its new one, or why not."""
    if repo is None:
        return held.paged_files(cwd, n, timeout)
    host, path = _api_path(repo, f"pulls/{n}/files?per_page=100")
    jq = ".[] | .filename, (.previous_filename // empty)"
    why, out = _gh(["api", *host, path, "--paginate", "--jq", jq], None, timeout)
    return why if why else [x.strip() for x in out.splitlines() if x.strip()]


VIEW_FIELDS = (
    "number,state,title,body,headRefOid,headRefName,baseRefName,isCrossRepository,statusCheckRollup,author,url"
)


def read_pr(repo: str, n: int, timeout: float = GH_TIMEOUT) -> dict[str, Any] | str:
    """One PR read from the forge now, by `gh -R` (no checkout needed): `{state, title, body, head, branch, base, fork,
    author, url, rollup, files, diff, diff_refused, truncated, comments}` — `state` `open`, `merged` or `closed`,
    `diff` cut at `DIFF_CUT`, or None with `diff_refused` the forge's words where it refuses the diff as too large —
    or why it could not be read."""
    why, out = _gh(["pr", "view", str(n), "-R", repo, "--json", VIEW_FIELDS], None, timeout)
    if why:
        return why
    try:
        v = json.loads(out or "null")
    except json.JSONDecodeError:
        return "gh pr view printed something that is not JSON"
    if not isinstance(v, dict):
        return "gh pr view printed something that is not a PR"
    files = pr_files(n, repo, timeout=timeout)
    if isinstance(files, str):
        return files
    why, diff = _gh(["pr", "diff", str(n), "-R", repo], None, timeout)
    if why and DIFF_TOO_LARGE not in why:
        return why
    refused = why
    bodies = comment_bodies(n, repo, timeout=timeout)
    if isinstance(bodies, str):
        return bodies
    author = v.get("author")
    return {
        "state": str(v.get("state") or "").lower(),
        "title": str(v.get("title") or ""),
        "body": str(v.get("body") or ""),
        "head": str(v.get("headRefOid") or ""),
        "branch": str(v.get("headRefName") or ""),
        "base": str(v.get("baseRefName") or ""),
        "fork": bool(v.get("isCrossRepository")),
        "author": str(author.get("login") or "") if isinstance(author, dict) else "",
        "url": str(v.get("url") or ""),
        "rollup": v.get("statusCheckRollup") or [],
        "files": files,
        "diff": None if refused else diff[:DIFF_CUT],
        "diff_refused": refused,
        "truncated": not refused and len(diff) > DIFF_CUT,
        "comments": bodies,
    }


# -- who waits on the merge -------------------------------------------------------------------------------------


def wrote(r: Any, n: int, branch: str) -> bool:
    """Whether record `r` wrote PR `n`: a `progress` entry names it, or its checkout's branch is the PR's head
    branch."""
    if any(e.ref == f"{workorders.PR_PREFIX}{n}" or e.pr == n for e in getattr(r, "progress", None) or ()):
        return True
    b = (getattr(r, "git", None) or {}).get("branch")
    return bool(b) and bool(branch) and b == branch


def authors(n: int, branch: str, records: Iterable[Any]) -> list[Any]:
    """The records that wrote PR `n`, its author first (§4.4 *The director's ready fields*): one whose branch or entry
    the PR is before one that names it only as a work order (`pr:<n>`, the PR another session wrote and it took), then
    one that took no such order before one that did, then the newest. `created` is in whole seconds, so it alone said
    which of two records made together was the author by whether a second turned between them (TD-3132). A record
    with no `repo` that wrote it by its branch alone comes after every record of the repo that wrote it: a session in
    a main checkout carries whatever branch that checkout has out, so checking out a PR's branch there does not make
    it the PR's (TD-3130)."""
    order = f"{workorders.PR_PREFIX}{n}"
    wrote_it = [r for r in records if wrote(r, n, branch)]
    of_repo = any(getattr(r, "repo", None) for r in wrote_it)

    def key(r: Any) -> tuple[bool, bool, bool, str]:
        entries = getattr(r, "progress", None) or ()
        named = any(e.ref == order or e.pr == n for e in entries)
        at_head = bool(branch) and (getattr(r, "git", None) or {}).get("branch") == branch
        own = at_head or any(e.pr == n and e.ref != order for e in entries)
        by_dir = of_repo and not getattr(r, "repo", None) and not named
        return not by_dir, own, not any(e.ref == order for e in entries), str(getattr(r, "created", "") or "")

    return sorted(wrote_it, key=key, reverse=True)


def waits_merge(n: int, branch: str, records: Iterable[Any], pr_orders: Mapping[str, Any] | None) -> bool:
    """Whether PR `n` waits on the person's merge (§4.9b *Acting by delegation*): its author's record is interactive,
    or it is a filing PR nobody holds (§4.4), listed in the reading's `pr_orders.filing` with no holder."""
    got = authors(n, branch, records)
    if got and not getattr(got[0], "unattended", True):
        return True
    po = pr_orders or {}
    return n in (po.get("filing") or []) and str(n) not in (po.get("held") or {})


def holders(n: int, branch: str, files: Iterable[str], records: Iterable[Any], author: Any | None) -> list[str]:
    """The live sessions other than `author` holding PR `n` (§4.9b *held by <session>*): as a work order (`pr:<n>`,
    or its branch checked out), or by its entry — a claim on an entry whose ledger file the PR changes."""
    pr = {"number": n, "branch": branch}
    ids = {m[1] for f in files if (m := _LEDGER_FILE.search(f))}
    out: list[str] = []
    for r in records:
        if r is author or (author is not None and getattr(author, "id", None) == getattr(r, "id", None)):
            continue
        claims = is_live(r) and any(e.ref in ids and e.status == "claimed" for e in r.progress)
        if workorders.holds_pr(r, pr) or claims:
            out.append(str(r.name or r.id))
    return out


# -- the merge, in the host agent's own tree -----------------------------------------------------------------------


def tree(root: Path | str, repo: str, base: str) -> Path | str:
    """The host agent's detached worktree of the home's checkout under `merges/<repo>/` (§4.9b), made at the first
    merge and moved to `origin/<base>` each time, fetched first. Its path, or why not."""
    where = paths.merges_dir() / repo
    git = ["git", "-C", str(root)]
    try:
        f = subprocess.run([*git, "fetch", "-q", "origin", base], capture_output=True, text=True, timeout=120)
        if f.returncode != 0:
            return ((f.stderr or "").strip().splitlines() or ["git fetch failed"])[-1][:200]
        if not (where / ".git").exists():
            where.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run([*git, "worktree", "prune"], capture_output=True, text=True, timeout=60)
            add = [*git, "worktree", "add", "-q", "--detach", str(where), f"origin/{base}"]
            cp = subprocess.run(add, capture_output=True, text=True, timeout=120)
        else:
            co = ["git", "-C", str(where), "checkout", "-q", "--detach", "--force", f"origin/{base}"]
            cp = subprocess.run(co, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"the merge tree could not be made: {type(e).__name__}"
    if cp.returncode != 0:
        return ((cp.stderr or "").strip().splitlines() or ["git worktree failed"])[-1][:200]
    return where


def gate_and_merge(where: Path | str, n: int, head: str, merged_by: str) -> tuple[str | None, list[str]]:
    """Cadence step 5 in `where`: the gate (`check_cadence.py --pr <n> --trailers`), then, once it passes,
    `forge.py squash-message` with `AGENT_NAME` the director seat's name (one `Merged-by:` trailer naming it), and
    `gh pr merge --squash --match-head-commit <head>` on that body. `(None, [])` once merged; else why not, with the
    gate's failed rows where it failed (`(why, rows)`)."""
    with tempfile.TemporaryDirectory(prefix="director-merge-") as d:
        out = Path(d)
        got = cadence.check(where, n, sync.GATE_TIMEOUT, trailers=out / "gate")
        if got is None:
            return "the gate gave no reading", []
        if got.get("verdict") != "pass":
            rows = [str(r) for r in got.get("failed") or []] or ["a row"]
            return GATE_FAIL.format(rows=", ".join(rows)), rows
        if why := sync.compose(where, n, out, merged_by=merged_by):
            return why, []
        try:
            sha = (out / "sha").read_text(encoding="utf-8").strip()
            subject = (out / "subject").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            return f"the composed squash could not be read: {e}", []
        if sha != head:
            return HEAD_MOVED.format(head=sha), []
        return sync.merge(where, n, head, subject=subject, body_file=out / "body"), []
