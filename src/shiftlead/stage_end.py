"""`ao stage end`: a session's one way to end its stage (design §4.9c *An outcome is the session's word, checked*, *A
verdict is on the stage record*, *One holder ends a stage*, *Where an outcome goes*, *Limits*; §4.7; TD-2050).

The host agent calls `call` through the `shiftlead.home_calls` entry point, since `sessionorc` never imports this
package. One repo's calls run one at a time: the store's lock is held from the record's read to its write. Each
outcome's fact is read here, from the session's worktree and the forge, never taken from the session. Nothing calls
this until a stage's session exists (TD-2051's offer); an audit's outcomes are `stage_audit_end`'s, and a job's
are `stage_job_end`'s.
"""

from __future__ import annotations

import functools
import json
import logging
import re
import subprocess
import tempfile
import urllib.parse
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, Protocol

import yaml

from sessionorc import board, entryid, held, ledger, ledgerboard, reports, workorders
from sessionorc.held import REST_FILES_CAP
from shiftlead import findings, flow3, homes, repoconfig, stage_audit_add, stage_question, stage_work
from shiftlead.flow3 import sets_aside
from shiftlead.stage_start import CHECK_WAITS
from shiftlead.stage_waits import BUILD_WAITS, WAITS_ASKED, Around, no_wait, road, wait_lines
from shiftlead.stagerecord import (
    HOME,
    StageStore,
    StateError,
    StateMoved,
    _now,
    ask_words,
    run_of,
    stage_words,
    where_now,
    with_closing,
)

GIT_TIMEOUT = 30.0
GH_TIMEOUT = 30.0
LIST_TIMEOUT = 60.0  # the paged files list, and the fetch where that list is cut: longer reads than one call
FILES_CAP = 100  # what `gh pr view --json files` returns at most
NEEDS_NO_REASON = ("work-pushed", "ship")
CHECK_WAITS_LIMIT = 3  # a live check's refused merges back to its stage, on the stage's one `refused` count
AUDIT_OUTCOMES = ("findings-filed", "nothing-found")
# an end between its session's create and the record that names it (§4.9c act 5, TD-2587)
NOT_RECORDED = "your start is not recorded yet, run it again"
CLOSED_UNMERGED = "closed-unmerged"  # a pull request's job alone, never a stage's (§4.9c's table, TD-2165)
PR_JOB_ALONE = f"{CLOSED_UNMERGED} ends a pull request's job alone"
CARRY_ON = "Carry on — a session makes the move that was stopped, and its limit on repeats starts over"
CARRY_ON_WAITS = "Carry on — the home sends this wait on as it was going, and asks you again at the next one"
ARCHIVE = "Archive the entry — the home archives it"
BUILD_ANYWAY = "Build it anyway — a session builds it in this stage again"
TRY_AGAIN = "Try the merge again — the home runs the gate and merges"

log = logging.getLogger(__name__)


class Refused(Exception):
    """The outcome is not taken and nothing was written: the words name the fact, and the session carries on."""


@dataclass(frozen=True)
class PullRequest:
    number: int
    head: str
    branch: str
    state: str
    fork: bool
    precheck: bool
    files: tuple[str, ...]
    base: str = "main"  # the branch it merges into, whose copy of the ledger a live check's blockers add to
    author: str = ""
    outside: str | None = None  # whose it is where not the org's own (`reports.outside`, §4.4, TD-3150)


def _unlisted(number: int, limit: str, why: object) -> Refused:
    """The one refusal where a long list of files cannot be read whole (§4.9c *A pull request's files are read
    whole*): the limit, what failed, and who can act."""
    said = str(why).removesuffix(": try again")
    return Refused(
        f"pull request #{number} changes {limit}, and they could not be listed ({said}): try again, and if it is "
        "refused again the person merges it by hand"
    )


class PullState(NamedTuple):
    """A pull request for an outcome that uses none of its files (`closed-unmerged`)."""

    number: int
    head: str
    state: str


def not_ours(pr: PullRequest) -> str | None:
    """Why no stage, job or audit run ends on an open pull request of this repo's own branches (§4.9c *Work in
    flight*): another login's not handed over, or one while the home's login is unread. None: the org's own, or a
    fork's, which each end names in its own words."""
    if pr.fork or pr.outside is None:
        return None
    if pr.outside == reports.LOGIN_UNREAD:
        return f"{pr.outside}: try again"
    return f"#{pr.number} is not the org's own: {pr.outside}"


class Records(NamedTuple):
    """Where the repo keeps its ledger and its board, relative to its root: what `check-waits` reads at a head."""

    ledger: str = "docs/ledger"
    board: str = "docs/user_attention"
    filing: tuple[str, ...] = ("docs/ledger", "docs/user_attention.md", "docs/user_attention")

    @classmethod
    def of(cls, root: str | Path) -> Records:
        rel = Path(workorders.board_rel(root))
        directory = rel.with_suffix("") if rel.suffix == ".md" else rel
        return cls(ledger.ledger_path(root), directory.as_posix(), tuple(workorders.filing_paths(root)))


Whose = Callable[[Mapping[str, Any]], str | None]  # the home's `reports.outside` of `{number, author, fork}`


class Facts(Protocol):
    """What the home reads for a check: the session's worktree and the forge."""

    def branch(self) -> str | None: ...
    def worktree_head(self) -> str | None: ...
    def fetched_head(self, branch: str) -> str | None: ...
    def pull_request(self, branch: str | None, number: int | None) -> PullRequest | None: ...
    def pull_state(self, branch: str | None, number: int | None) -> PullState | None: ...  # no files read
    def post_review(self, number: int, body: str) -> None: ...
    def text_at(self, path: str, ref: str) -> str | None: ...  # a file's text at `ref` on the forge, None if absent
    def names_at(self, path: str, ref: str) -> list[str]: ...  # the file names of a directory at `ref` on the forge


class ForgeFacts:
    """The facts as git and `gh` give them, from the session's worktree `directory`. `whose` says whose a pull request
    is, by the home's login and the person's hand-overs (`reports.outside`); with none, it is not known."""

    def __init__(self, directory: str | Path, whose: Whose | None = None) -> None:
        self.directory = str(directory)
        self.whose = whose or (lambda pr: reports.outside(pr, None))

    def _git(self, *args: str) -> str | None:
        try:
            cp = subprocess.run(
                ["git", "-C", self.directory, *args], capture_output=True, text=True, timeout=GIT_TIMEOUT, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            raise Refused("the session's worktree could not be read: try again") from None
        return cp.stdout.strip() or None if cp.returncode == 0 else None

    def _gh(self, *args: str, timeout: float = GH_TIMEOUT) -> str:
        try:
            cp = subprocess.run(
                ["gh", *args], capture_output=True, text=True, timeout=timeout, cwd=self.directory, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            raise Refused("the forge could not be asked: try again") from None
        if cp.returncode != 0:
            said = ((cp.stderr or "").strip().splitlines() or ["no reason given"])[-1][:200]
            raise Refused(f"the forge did not answer ({said}): try again")
        return cp.stdout

    def branch(self) -> str | None:
        return self._git("symbolic-ref", "--short", "-q", "HEAD")

    def worktree_head(self) -> str | None:
        return self._git("rev-parse", "HEAD")

    def fetched_head(self, branch: str) -> str | None:
        """The commit this worktree last fetched for `branch`, from its own `FETCH_HEAD`: `refs/remotes/origin/*` are
        shared by every worktree of the repo, so a sibling's push moves them under a reviewer that never read it."""
        return self.fetched_heads().get(branch)

    def fetched_heads(self) -> dict[str, str]:
        """Every branch this worktree's `FETCH_HEAD` names, with the commit fetched for it (the first line of each)."""
        where = self._git("rev-parse", "--git-path", "FETCH_HEAD")
        if not where:
            return {}
        try:
            text = (Path(self.directory) / where).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {}
        out: dict[str, str] = {}
        for line in text.splitlines():
            sha, _, rest = line.partition("\t")
            _merge, _, said = rest.partition("\t")
            if said.startswith("branch '") and (cut := said.rfind("' of ")) > 0:
                out.setdefault(said[len("branch '") : cut], sha)
        return out

    def _view(self, branch: str | None, number: int | None, fields: str) -> dict[str, Any] | None:
        """The row of pull request `number`, or of the one open on this repo from `branch`; None where there is none."""
        if number is not None:
            rows = [json.loads(self._gh("pr", "view", str(number), "--json", fields))]
        elif branch:
            listed = self._gh("pr", "list", "--head", branch, "--state", "open", "--json", fields)
            rows = [r for r in json.loads(listed) if not r.get("isCrossRepository")]
        else:
            return None
        return rows[0] if len(rows) == 1 else None

    def pull_state(self, branch: str | None, number: int | None) -> PullState | None:
        r = self._view(branch, number, "number,headRefOid,state,isCrossRepository")
        if r is None:
            return None
        return PullState(int(r["number"]), str(r.get("headRefOid") or ""), str(r.get("state") or "").upper())

    def pull_request(self, branch: str | None, number: int | None) -> PullRequest | None:
        fields = "number,headRefOid,headRefName,baseRefName,state,isCrossRepository,statusCheckRollup,files,author"
        r = self._view(branch, number, fields)
        if r is None:
            return None
        green = reports.at_done(r, [reports.PRECHECK_CONTEXT], precheck=True)["word"] == "green"
        author = r.get("author")
        author = str(author.get("login") or "") if isinstance(author, dict) else ""
        fork = bool(r.get("isCrossRepository"))
        return PullRequest(
            number=int(r["number"]),
            head=str(r.get("headRefOid") or ""),
            branch=str(r.get("headRefName") or ""),
            state=str(r.get("state") or "").upper(),
            fork=fork,
            precheck=green,
            files=self._files(r),
            base=str(r.get("baseRefName") or "main"),
            author=author,
            outside=self.whose({"number": int(r["number"]), "author": author, "fork": fork}),
        )

    def _files(self, row: dict[str, Any]) -> tuple[str, ...]:
        """The pull request's files (§4.9c *A pull request's files are read whole*). The JSON field stops at 100, so a
        list that long is read from the REST files list, every page, and where that one is cut too, from git. Never
        from the pull request's diff, which the forge refuses past a size."""
        files = tuple(str(f.get("path")) for f in row.get("files") or [])
        if len(files) < FILES_CAP:
            return files
        number = int(row["number"])
        path = f"repos/{{owner}}/{{repo}}/pulls/{number}/files?per_page=100"
        try:
            said = self._gh("api", path, "--paginate", "--jq", ".[].filename", timeout=LIST_TIMEOUT)
        except Refused as e:
            raise _unlisted(number, f"{FILES_CAP} files or more", e) from None
        files = tuple(f for f in said.split("\n") if f)
        if len(files) < REST_FILES_CAP:
            return files
        return self._files_from_git(number, str(row.get("headRefOid") or ""))

    def _files_from_git(self, number: int, head: str, renames: str = "-M") -> tuple[str, ...]:
        """The files between the merge base and the head, both fetched first; a renamed file's old name too under
        `renames` `--no-renames`. The base's commit is read by REST: `gh pr
        view` has no field for it (gh 2.46.0). `FETCH_HEAD` is left as it is: a review's check reads there what its
        session fetched (`fetched_head`)."""
        over = f"more files than the forge lists ({REST_FILES_CAP})"
        try:
            base = self._gh("api", f"repos/{{owner}}/{{repo}}/pulls/{number}", "--jq", ".base.sha").strip()
        except Refused as e:
            raise _unlisted(number, over, e) from None
        fetch = ["fetch", "--quiet", "--no-write-fetch-head", "origin", base, head]
        diff = ["diff", "--name-only", "-z", renames, "-l0", "--no-ext-diff", f"{base}...{head}", "--"]
        out = ""
        for args in (fetch, diff):
            try:
                cp = subprocess.run(
                    ["git", "-C", self.directory, *args],
                    capture_output=True,
                    text=True,
                    errors="surrogateescape",
                    timeout=LIST_TIMEOUT,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                why = type(e).__name__
            else:
                if cp.returncode == 0:
                    out = cp.stdout
                    continue
                why = ((cp.stderr or "").strip().splitlines() or ["no reason given"])[-1][:200]
            raise _unlisted(number, over, f"git {args[0]}: {why}")
        return tuple(f for f in out.split("\0") if f)

    def _contents(self, path: str, ref: str, *, raw: bool) -> str | None:
        """The forge's contents API at `ref` (`gh api`, in this repo): None where it has no such path."""
        args = ["api", f"repos/{{owner}}/{{repo}}/contents/{path}?ref={ref}"]
        if raw:
            args[1:1] = ["-H", "Accept: application/vnd.github.raw"]
        try:
            return self._gh(*args)
        except Refused as e:
            if "Not Found" in str(e) or "HTTP 404" in str(e):
                return None
            raise

    def text_at(self, path: str, ref: str) -> str | None:
        return self._contents(path, ref, raw=True)

    def names_at(self, path: str, ref: str) -> list[str]:
        got = self._contents(path, ref, raw=False)
        rows = json.loads(got) if got else []
        return [str(r.get("name")) for r in rows if isinstance(r, dict) and r.get("type") == "file"]

    def close_pull_request(self, number: int, comment: str, branch: str) -> None:
        """Close pull request `number` with `comment` and delete its branch `branch` on the forge (an audit's fix pull
        request its run does not hand on, §4.9c, TD-3039; one whose entry the person's answer archives, TD-3413).
        Neither step touches local git: `gh pr close
        --delete-branch` run inside the repo would check out the default branch and delete the local branch first, which
        fails where a worktree holds either. The comment is posted once: a close that failed after it is tried again
        without another. A delete that fails once the pull request is closed is logged, never
        raised: the close is what the end waits on."""
        said = json.loads(self._gh("pr", "view", str(number), "--json", "comments"))
        if comment not in [c.get("body") for c in said.get("comments") or []]:
            self._comment(number, comment)
        self._gh("pr", "close", str(number))
        if not branch:
            return
        ref = urllib.parse.quote(branch, safe="/")
        try:
            self._gh("api", "-X", "DELETE", f"repos/{{owner}}/{{repo}}/git/refs/heads/{ref}")
        except Refused as e:
            log.warning("pull request #%s is closed but its branch %s was not deleted: %s", number, branch, e)

    def open_pull_requests(self) -> list[dict[str, Any]]:
        """The repo's open pull requests as the forge lists them now, every page: `number`, `branch`, `head`, `author`,
        `fork`, `draft`, `state` and `outside` (`whose`). `Refused` on a failed or partial answer, never a short
        list."""
        said = self._gh(
            "api",
            "--paginate",
            "repos/{owner}/{repo}/pulls?state=open&per_page=100",
            "--jq",
            ".[] | {number, branch: .head.ref, head: .head.sha, author: .user.login, draft,"
            " fork: (.head.repo.full_name != .base.repo.full_name)}",
        )
        rows: list[dict[str, Any]] = []
        for line in said.splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                row["number"] = int(row["number"])
            except (ValueError, TypeError, KeyError):
                raise Refused("the forge's list of open pull requests could not be read: try again") from None
            row["state"] = "open"
            row["outside"] = self.whose({"number": row["number"], "author": row.get("author"), "fork": row.get("fork")})
            rows.append(row)
        return rows

    def files_of(self, number: int) -> list[str]:
        """Every file pull request `number` changes, a renamed one's old name too, or `Refused`."""
        files = held.paged_files(self.directory, number, GH_TIMEOUT)
        if files == held.FILES_CUT:  # both names of a rename, as the forge's list gives them
            try:
                head = self._gh("api", f"repos/{{owner}}/{{repo}}/pulls/{number}", "--jq", ".head.sha").strip()
            except Refused as e:
                raise _unlisted(number, f"more files than the forge lists ({REST_FILES_CAP})", e) from None
            return list(self._files_from_git(number, head, "--no-renames"))
        if isinstance(files, str):
            raise Refused(f"the files of pull request #{number} could not be read ({files}): try again")
        return files

    def post_review(self, number: int, body: str) -> None:
        said = json.loads(self._gh("pr", "view", str(number), "--json", "comments"))
        reviews = [
            c.get("body") for c in said.get("comments") or [] if str(c.get("body")).startswith("cadence-review:")
        ]
        if reviews and reviews[-1] == body:
            return  # a repeated call after a crash; only the latest counts, since the gate's row reads the latest
        self._comment(number, body)

    def _comment(self, number: int, body: str) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as f:
            f.write(body)
            f.flush()
            self._gh("pr", "comment", str(number), "--body-file", f.name)


class NodeFacts(ForgeFacts):
    """A node session's facts: its worktree as the node read it (`worktree_reading`), the forge from the home's own
    checkout of the same origin, since the session's directory is not on this machine."""

    def __init__(self, root: str | Path, seen: dict[str, Any], whose: Whose | None = None) -> None:
        super().__init__(root, whose)
        self.seen = seen

    def branch(self) -> str | None:
        return self.seen.get("branch") or None

    def worktree_head(self) -> str | None:
        return self.seen.get("head") or None

    def fetched_heads(self) -> dict[str, str]:
        return {str(k): str(v) for k, v in (self.seen.get("fetched") or {}).items()}


def worktree_reading(directory: str) -> dict[str, Any]:
    """What the home needs of a worktree on this node: `{branch, head, fetched, origin}`, or `{refused: …}`."""
    facts = ForgeFacts(directory)
    try:
        return {
            "branch": facts.branch(),
            "head": facts.worktree_head(),
            "fetched": facts.fetched_heads(),
            "origin": facts._git("remote", "get-url", "origin"),
        }
    except Refused as e:
        return {"refused": str(e)}


def destination(stage: dict[str, Any], outcome: str, doc: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Where `outcome` goes from `stage`, as `{to, limit, answers, refused}`; unwritten, to the person. `check-waits`
    is written by no flow: its move is fixed, to merge, and a refused merge back to this stage at most three times.
    `build-waits` is written by none either: it goes where `work-pushed` leads, read off `doc`."""
    if outcome == BUILD_WAITS:
        return road(doc or {}, stage)
    if outcome == CHECK_WAITS:
        return {"to": "merge", "refused": {"to": flow3.key_of(stage.get("name")), "limit": CHECK_WAITS_LIMIT}}
    raw = stage.get(outcome, "person")
    got = dict(raw) if isinstance(raw, dict) else {"to": raw}
    to = str(got.get("to"))
    got["to"] = to if to in flow3.FIXED else flow3.key_of(to)
    return got


REVIEW_VERDICTS = ("ship", "changes-wanted")


def counts(outcome: str, findings: int | None, blocking: int | None) -> tuple[int, int] | None:
    """A review's `(n, m)`, its findings and those it would not ship with, from `--findings` and `--blocking` (§4.9c
    *A review counts its findings*), or None for an outcome that takes neither; `Refused` where they do not hold."""
    if blocking is not None and findings is None:
        raise Refused("--blocking needs --findings: give every finding's count, then those you would not ship with")
    if outcome not in REVIEW_VERDICTS:
        if findings is not None:
            raise Refused(f"--findings and --blocking are a review's, given with ship or changes-wanted: not {outcome}")
        return None
    n, m = int(findings or 0), int(blocking or 0)
    if n < 0 or m < 0:
        raise Refused("--findings and --blocking are counts, 0 or more")
    if m > n:
        raise Refused(f"--blocking {m} is more than --findings {n}: those you would not ship with are among them")
    if outcome == "changes-wanted" and m < 1:
        raise Refused("changes-wanted needs --findings and --blocking, at least 1 you would not ship with")
    if outcome == "ship" and m > 0:
        raise Refused(f"ship with --blocking {m}: a finding you would not ship with is changes-wanted")
    return n, m


def _review_body(
    stage: dict[str, Any], caller: str, verdict: str, head: str, files: tuple[str, ...], why: str, count: int
) -> str:
    """The `cadence-review:` comment the gate's review row reads (§4.9c *The gate's review row needs no new input*):
    `count` is the review's `--findings`."""
    what = "docs" if files and all(f.startswith("docs/") or f.endswith(".md") for f in files) else "code"
    lines = [f"cadence-review: {verdict} · {stage['model']} · {what} · {count} findings", "", f"Read at {head}."]
    if why:
        lines += ["", why]
    return "\n".join([*lines, "", f"— {caller} (stage {flow3.key_of(stage['name'])})"])


def _moved_readme(facts: Facts, records: Records, ref: str) -> str | None:
    """The ledger's `README.md` (or its one file) at `ref` where it is a moved repo's (§4.4b), else None."""
    path = records.ledger if records.ledger.endswith(".md") else f"{records.ledger}/{ledgerboard.LEDGER_README}"
    text = facts.text_at(path, ref)
    return text if text is not None and ledger.is_moved(text) else None


def _sentenced_gate(entry: Mapping[str, Any], kind: str, who: str, readme: str) -> dict[str, Any] | None:
    """A moved entry's `kind (who)` gate as `ledgerboard.person_gate` reads it, where it has its sentence and the
    ledger's `People:` names `who`; None otherwise."""
    said = ledgerboard.person_gate(str(entry.get("text") or ""))
    if said is None or said["kind"] != kind or said["person"].lower() != who.lower() or not said["sentence"]:
        return None
    return said if who.lower() in {p.lower() for p in ledgerboard.ledger_people(readme) or []} else None


def _left_to_a_last_step(facts: Facts, records: Records, tid: str, pr: PullRequest) -> bool:
    """Whether `tid`, open at the pull request's head of a moved repo, waits on a person's **Last step** and on nothing
    else (§4.4b *What finishes an entry's work stays on it*)."""
    readme = _moved_readme(facts, records, pr.base)
    entry = None if readme is None else _entry_at(facts, records, tid, pr.head)
    if readme is None or entry is None:
        return False
    gates = ledgerboard.parse_gates(entry.get("blocked_raw"), moved=True)
    if len(gates["steps"]) != 1 or any(gates[k] for k in ("ids", "decisions", "until", "events", "retired", "bad")):
        return False
    said = _sentenced_gate(entry, "step", gates["steps"][0], readme)
    return said is not None and said["last"]


def _check_pushed(
    record: dict[str, Any],
    stage: dict[str, Any],
    where: dict[str, Any],
    doc: dict[str, Any],
    facts: Facts,
    records: Records,
    repo: str = "",
) -> tuple[PullRequest, bool]:
    """`work-pushed`'s fact, and the first place the entry's branch and pull request are written (§4.9c): the pull
    request, and whether it leaves the entry open behind a person's last step in place of the archive."""
    tid = record["id"]
    pr = _pushed_pr(record, facts, repo)
    after = _stage_or_none(doc, where["to"])
    if not (stage["does"] == "build" and after is not None and after["does"] == "build") and not pr.precheck:
        raise Refused(f"pull request #{pr.number}'s precheck is not green at its head")
    if stage["does"] == "build" and (where["to"] == "merge" or (after is not None and after["does"] == "review")):
        archived = f"docs/ledger/archive/{tid}.md"
        gone = any(f == archived or f.endswith(f"/archive/{tid}.md") for f in pr.files)
        left = not gone and _left_to_a_last_step(facts, records, tid, pr)
        if not gone and not left:
            instead = ""
            if _moved_readme(facts, records, pr.base) is not None:
                instead = (
                    ", or where only the person's last step is left, leave it open with `step (<person>)` and its "
                    "**Last step:** and nothing else in its `Blocked by`"
                )
            raise Refused(f"pull request #{pr.number} does not archive {tid}: archive the entry on the branch{instead}")
        _check_findings(facts, records, tid, pr)
        return pr, left
    return pr, False


def _check_findings(facts: Facts, records: Records, tid: str, pr: PullRequest) -> None:
    """An entry with a `Group:` has an end on each finding (§4.9c *A build ends each finding, and may leave the
    rest*): read at the pull request's head and on the default branch, asked of the forge for this check. A live check
    is checked as before."""

    def at(ref: str, other: str, *, archived: bool = True) -> str | None:
        def read(path: str) -> str | None:
            return facts.text_at(path, ref)

        return findings.entry_text(read, records.ledger, other, archived=archived)

    head, base = at(pr.head, tid), at(pr.base, tid)
    found = ledgerboard.entries(head or base or "")
    if found and ledgerboard.first_word(found[0]["fields"].get("kind")) == "live-check":
        return

    def added(other: str) -> str | None:
        return None if at(pr.base, other) is not None else at(pr.head, other, archived=False)

    if why := findings.refusal(tid, head, base, functools.partial(at, pr.head), added):
        raise Refused(why)


def _pushed_pr(record: dict[str, Any], facts: Facts, repo: str = "") -> PullRequest:
    """The entry's pull request, open on this repo at the worktree's head, from the branch the record or worktree
    names: a branch first written here holds the entry's id and no other."""
    tid = record["id"]
    branch = record.get("branch") or facts.branch()
    if not branch:
        raise Refused("this worktree is on no branch: work on the entry's branch and push it")
    if not record.get("branch") and stage_work.named_ids(branch, tid, repo) != {tid}:
        raise Refused(f"the branch {branch} does not name {tid} alone: an entry's branch holds its id and no other")
    pr = facts.pull_request(branch, record.get("pr"))
    if pr is None:
        raise Refused(f"the branch {branch} has no open pull request of this repo: open it, then end the stage")
    if pr.fork or pr.state != "OPEN":
        raise Refused(f"pull request #{pr.number} is not open on this repo")
    if why := not_ours(pr):
        raise Refused(why)
    if facts.worktree_head() != pr.head:
        raise Refused(f"this worktree's head is not pull request #{pr.number}'s head: push your work")
    return pr


def _entry_at(facts: Facts, records: Records, tid: str, ref: str) -> dict[str, Any] | None:
    """The entry `tid` as its own file holds it at `ref`, or None where that file is not there."""
    text = facts.text_at(f"{records.ledger}/{tid}.md", ref)
    found = ledgerboard.entries(text or "")
    return {**found[0], "text": text} if found else None


def _decide_open(facts: Facts, records: Records, tid: str, gate: str, ref: str) -> bool:
    """Whether the board at `ref` holds an open `decide` item whose Context names `tid`'s `gate`."""
    for name in facts.names_at(records.board, ref):
        if not name.endswith(".md") or not ledgerboard.is_item_id(name[: -len(".md")]):
            continue
        item = ledgerboard.parse_item(facts.text_at(f"{records.board}/{name}", ref) or "", name)
        if item is None or item.kind != "decide" or item.closed is not None:
            continue
        with ledgerboard.prefixed((entryid.prefix_of(tid),)):  # the Context names the entry as its heading does
            ref_of, named = ledgerboard._item_gate(item)
        if ref_of and ledgerboard._num(ref_of) == ledgerboard._num(tid) and " ".join(str(named).split()) == gate:
            return True
    return False


def _holding(
    facts: Facts, records: Records, tid: str, entry: dict[str, Any], ref: str, was: str | None, base_ref: str
) -> list[str]:
    """The blockers the entry's `Blocked by` at `ref` adds to `was`, the default branch's value, that hold at `ref`
    (§4.9c *An outcome is the session's word, checked*, `check-waits`): an id whose entry file is there and not
    archived, an `until` after today's UTC day, an `event` whose section the entry holds, and a `decision` with its
    open `decide` item on the board. A moved repo's (§4.4b) person's gate, `decision` or `step`, holds by the entry
    alone: its sentence, a person `People:` names, and for a `decision` an answer that lifts."""
    readme = _moved_readme(facts, records, base_ref)
    moved = readme is not None
    now = ledgerboard.parse_gates(entry.get("blocked_raw"), moved=moved)
    before = ledgerboard.parse_gates(was, moved=moved)
    today = datetime.now(UTC).date().isoformat()
    out: list[str] = []
    for item in now["ids"]:
        if item not in before["ids"] and "#" not in item and facts.text_at(f"{records.ledger}/{item}.md", ref):
            out.append(item)
    out += [f"until {d}" for d in now["until"] if d not in before["until"] and d > today]
    text = str(entry.get("text") or "")
    out += [f"event ({n})" for n in now["events"] if n not in before["events"] and f"**Event ({n}):**" in text]
    if readme is not None:
        for kind in ("decision", "step"):
            had = {w.lower() for w in before[f"{kind}s"]}
            for who in now[f"{kind}s"]:
                said = None if who.lower() in had else _sentenced_gate(entry, kind, who, readme)
                if said is not None and (kind == "step" or said["answers"] is not None):
                    out.append(f"{kind} ({who.lower()})")
        return out
    for who in now["decisions"]:
        gate = f"decision ({who.lower()})"
        if who.lower() not in {w.lower() for w in before["decisions"]} and _decide_open(facts, records, tid, gate, ref):
            out.append(gate)
    return out


def _kind_at(facts: Facts, records: Records, tid: str, ref: str) -> str:
    """The entry's `Kind:` word as its file holds it at `ref`, "" where the file is not there."""
    entry = _entry_at(facts, records, tid, ref)
    return ledgerboard.first_word(entry["fields"].get("kind")) if entry is not None else ""


def _left_open(facts: Facts, records: Records, tid: str, pr: PullRequest) -> tuple[dict[str, Any] | None, str]:
    """`(the entry at the head, "")` of a pull request that changes the ledger and the board alone and leaves the
    entry open, else `(None, why not)`. The reading both waits and `_waiting_mark` share; the precheck is not asked."""
    outside = [f for f in pr.files if not reports.filing([f], records.filing)]
    if outside:
        return None, f"pull request #{pr.number} changes {outside[0]}, outside the ledger and the board"
    archived = any(f.endswith(f"/archive/{tid}.md") for f in pr.files)
    head = None if archived else _entry_at(facts, records, tid, pr.head)
    return head, "" if head is not None else f"pull request #{pr.number} archives {tid}"


def _records_alone(facts: Facts, records: Records, tid: str, pr: PullRequest, archived: str) -> dict[str, Any]:
    """The entry at the head of a pull request that makes its entry wait (`check-waits`, `build-waits`): its precheck
    green, the ledger and the board alone changed, and the entry left open."""
    if not pr.precheck:
        raise Refused(f"pull request #{pr.number}'s precheck is not green at its head")
    head, why = _left_open(facts, records, tid, pr)
    if head is None:
        raise Refused(f"{why}: {archived}" if " archives " in why else why)
    return head


def _handed_nothing(record: dict[str, Any], facts: Facts, repo: str = "") -> PullRequest | None:
    """The open pull request of this repo, the org's own, that an `other` or a `not-needed` leaves (§4.9c *An end that
    hands nothing over keeps its pull request*): the one the record names, else the one on the worktree's branch where
    that holds this entry's id and no other. None: there is none. `Refused` where the forge did not say."""
    branch, number = record.get("branch"), record.get("pr")
    if not number:
        branch = facts.branch()
        if not branch or stage_work.named_ids(branch, record["id"], repo) != {record["id"]}:
            return None
    pr = facts.pull_request(branch, number)
    if pr is None or pr.fork or pr.state != "OPEN":
        return None
    if pr.outside == reports.LOGIN_UNREAD:
        raise Refused(f"{pr.outside}: try again")
    return None if pr.outside else pr


def _waiting_mark(facts: Facts, records: Records, around: Around, tid: str, pr: PullRequest) -> str | None:
    """The wait outcome whose mark such a pull request takes, where it makes its entry wait, else None. The mark says
    what a merge would mean, not that it may merge: the precheck, a draft, the Log line and the count are not asked."""
    base = _entry_at(facts, records, tid, pr.base)
    if base is None:
        return None
    kind = ledgerboard.first_word(base["fields"].get("kind"))
    head = None if kind == "design-first" else _left_open(facts, records, tid, pr)[0]
    if head is None:
        return None
    if kind == "live-check":
        added = _holding(facts, records, tid, head, pr.head, base.get("blocked_raw"), pr.base)
        return CHECK_WAITS if added else None
    return BUILD_WAITS if _no_wait(facts, records, around, tid, pr, head, base) is None else None


def _no_wait(
    facts: Facts,
    records: Records,
    around: Around,
    tid: str,
    pr: PullRequest,
    head: dict[str, Any],
    base: dict[str, Any],
) -> str | None:
    """`stage_waits.no_wait` of `pr`, its readings taken from the forge."""

    def open_at_head(item: str) -> str | None:
        return facts.text_at(f"{records.ledger}/{item}.md", pr.head)

    return no_wait(
        tid,
        head,
        base,
        moved=_moved_readme(facts, records, pr.base) is not None,
        today=datetime.now(UTC).date(),
        read=open_at_head,
        parts=_new_parts(facts, records, tid, pr),
        around=around,
    )


def _read_verdict(record: Mapping[str, Any], number: int) -> bool:
    """Whether a review stage has given pull request `number` a verdict: a stage passed gave none. A verdict names the
    pull request it read, since a record outlives one; one written before it did is the record's own."""
    verdicts = (record.get("verdicts") or {}).values()
    return any(not v.get("passed") and v.get("pr", record.get("pr")) == number for v in verdicts)


def _check_waits(
    record: dict[str, Any], stage: dict[str, Any], facts: Facts, records: Records, repo: str = ""
) -> PullRequest:
    """`check-waits`'s fact (§4.9c *A live check under a flow*): a live check's pull request of ledger and board files
    alone that leaves the entry open behind a blocker it adds and that holds."""
    if stage["does"] not in flow3.WRITES:
        raise Refused(f"{CHECK_WAITS} is taken on a design or build stage alone")
    tid = str(record["id"])
    pr = _pushed_pr(record, facts, repo)
    base = _entry_at(facts, records, tid, pr.base)
    if base is None or ledgerboard.first_word(base["fields"].get("kind")) != "live-check":
        raise Refused(f"{tid} is not a live check on {pr.base}: {CHECK_WAITS} is a live check's alone")
    head = _records_alone(facts, records, tid, pr, "a check that holds ends with work-pushed")
    if not _holding(facts, records, tid, head, pr.head, base.get("blocked_raw"), pr.base):
        gate = (
            "a `step` or a `decision` with its sentence on the entry"
            if _moved_readme(facts, records, pr.base) is not None
            else "a `decision` with its open `decide` item"
        )
        raise Refused(
            f"pull request #{pr.number} adds no blocker that holds to {tid}'s Blocked by: an open entry's id, an "
            f"`until` after today, an `event` with its section, or {gate}"
        )
    return pr


def _new_parts(facts: Facts, records: Records, tid: str, pr: PullRequest) -> list[str]:
    """The entries `pr` files that are open at its head and `Part of:` `tid`."""
    out = []
    for name in pr.files:
        m = re.fullmatch(f"{re.escape(records.ledger)}/{entryid.FILE_FROM_1}", name)
        if m is None or m.group(1) == tid or facts.text_at(name, pr.base) is not None:
            continue
        found = ledgerboard.entries(facts.text_at(name, pr.head) or "")
        parent = ledgerboard.parse_part_of(found[0].get("part_of_raw"))[0] if found else None
        if parent and entryid.number(parent) == entryid.number(tid):
            out.append(m.group(1))
    return out


def _check_build_waits(
    record: dict[str, Any], stage: dict[str, Any], facts: Facts, records: Records, around: Around, repo: str = ""
) -> tuple[PullRequest, int]:
    """`build-waits`'s facts (§4.9c *A build whose entry has to wait*): the pull request, and the `build waits:` lines
    the entry's Log holds on the default branch."""
    if stage["does"] != "build":
        raise Refused(f"{BUILD_WAITS} is taken on a build stage alone")
    tid = str(record["id"])
    pr = _pushed_pr(record, facts, repo)
    base = _entry_at(facts, records, tid, pr.base)
    if base is None:
        raise Refused(f"{tid} has no entry file on {pr.base}")
    kind = ledgerboard.first_word(base["fields"].get("kind"))
    if kind == "live-check":
        raise Refused(f"{tid} is a live check: end with `{CHECK_WAITS}`")
    if kind == "design-first":
        try:
            has_part = around.has_part(tid)
        except OSError as e:
            raise Refused(f"whether {tid} has a part could not be read ({e}): try again") from None
        if has_part:
            raise Refused(f"{tid} is a design with a part: end with `design-needs-changing`")
    head = _records_alone(facts, records, tid, pr, "work that is done ends with work-pushed")
    waits = wait_lines(base["text"])
    if wait_lines(head["text"]) <= waits:
        raise Refused(
            f"pull request #{pr.number} adds no note to {tid}'s Log whose words start `build waits: `: write what it "
            f'waits for with `ledger.py note {tid} "build waits: …"`'
        )
    why = _no_wait(facts, records, around, tid, pr, head, base)
    if why is not None:
        raise Refused(f"pull request #{pr.number} does not make {tid} wait: {why}")
    return pr, waits


def _check_read(record: dict[str, Any], facts: Facts, *, ship: bool) -> tuple[PullRequest, str]:
    """The pull request a review stage read and the head it read: for `ship`, the head has not moved since."""
    pr = facts.pull_request(record.get("branch"), record.get("pr"))
    if pr is None or pr.state != "OPEN":
        raise Refused("this entry has no open pull request to give a verdict on")
    read = facts.fetched_head(pr.branch)
    if ship and read != pr.head:
        raise Refused(f"pull request #{pr.number}'s head is {pr.head[:12]}, not what you read: fetch and read again")
    return pr, read or pr.head


def _stage_or_none(doc: dict[str, Any], key: str) -> dict[str, Any] | None:
    for st in doc.get("stages") or []:
        if isinstance(st, dict) and flow3.key_of(st.get("name")) == key:
            return st
    return None


def _flow_answers(where: Mapping[str, Any]) -> dict[str, Any]:
    """The answers the flow writes for a move to the person, in its words, each to the stage it names."""
    offered = (where.get("answers") or {}).items()
    return {f"{label} — a session takes it to {flow3.key_of(to)}": flow3.key_of(to) for label, to in offered}


def aside_stages(
    record: Mapping[str, Any], doc: Mapping[str, Any], *, design: bool = False, live_check: bool = False
) -> frozenset[str]:
    """The stages a move to which would set an open pull request of `record`'s aside."""
    keys = (flow3.key_of(st.get("name")) for st in doc.get("stages") or [] if isinstance(st, Mapping))
    return frozenset(k for k in keys if sets_aside(record, doc, k, design=design, live_check=live_check))


def set_aside_mark(stage: str, reason: str) -> dict[str, Any]:
    """The mark the write of a move into a design leaves for the tick's act (§4.9c *The mark*): the stage left, why,
    and the numbers of the pull requests the act has closed."""
    return {"stage": stage, "reason": " ".join(str(reason or "").split()), "closed": []}


def goes(
    record: Mapping[str, Any], doc: Mapping[str, Any], key: str, outcome: str, where: Mapping[str, Any]
) -> tuple[str, dict[str, Any] | None]:
    """Where `outcome` takes the entry from the stage `key` now, and the move a limit or the cap stopped, where one did
    (§4.9c *Where an outcome goes*, *Limits*): a move's own limit is read before the cap."""
    to, count = str(where["to"]), f"{key}:{outcome}"
    waited = int(where.get("waits") or 0)
    if outcome == BUILD_WAITS and to != "person" and waited >= WAITS_ASKED:
        return "person", {"to": to, "count": count, "waits": waited, "head": where.get("head")}
    if to in flow3.FIXED:
        return to, None
    limit = where.get("limit")
    if limit is not None and int((record.get("counts") or {}).get(count, 0)) >= int(limit):
        return "person", {"to": to, "count": count}
    if int(record.get("moves") or 0) >= int(doc.get("max-moves", flow3.MAX_MOVES)):
        return "person", {"to": to, "count": count, "cap": True}
    return to, None


def _answers(
    stage: dict[str, Any], key: str, outcome: str, where: dict[str, Any], stopped: bool, *, waited: bool = False
) -> dict[str, Any]:
    """The answers a move to the person offers, each to the move it makes (§4.9c): `blocked` takes the stopped move,
    `archive` is the home's. The store adds *Not yet* and then *Something else*, which goes back to the stage that
    asked."""
    out: dict[str, Any] = {}
    if stopped:
        out[CARRY_ON_WAITS if waited else CARRY_ON] = {"blocked": True}
    elif outcome == "not-needed":
        out[ARCHIVE] = {"archive": True}
        out[BUILD_ANYWAY] = key
    out.update(_flow_answers(where))
    if not out:
        out[f"Back to {stage['name']} — a session takes it back to this stage"] = key
    return out


def _to_person(
    store: StageStore,
    record: dict[str, Any],
    doc: Mapping[str, Any],
    stage: dict[str, Any],
    key: str,
    outcome: str,
    reason: str,
    where: dict[str, Any],
    person: str,
    blocked: dict[str, Any] | None,
    head: str | None = None,
    question: stage_question.Question | None = None,
    by: str | None = None,
    *,
    design: bool = False,
    live_check: bool = False,
) -> None:
    """The move's intent: the session's `question`, written by `by`, or with none the fallback (§4.9c)."""
    if question is not None:
        full = " ".join(reason.split())
        parts = {**question.parts, "links": store.links(record, head), "full": full or None, "by": by}
        store.record_intent(
            record["id"],
            person,
            question.ask,
            full or question.parts["about"],
            question.answers,
            blocked=blocked,
            base=record,
            parts=parts,
        )
        return
    ask = ask_words(key, outcome)
    if blocked is not None:
        where = {"to": "person"}
    answers = with_closing(
        _answers(stage, key, outcome, where, blocked is not None, waited=bool(blocked and blocked.get("waits"))),
        record.get("pr"),
        aside=aside_stages(record, doc, design=design, live_check=live_check),
        stopped=str(blocked["to"]) if blocked else None,
    )
    said = " ".join(reason.split())
    facts = f"The session in {stage_words(key)} ended it as {outcome.replace('-', ' ')}."
    parts = store.fallback(record, facts, said or facts, head=head)
    store.record_intent(record["id"], person, ask, said or facts, answers, blocked=blocked, base=record, parts=parts)


def _apply(
    store: StageStore,
    record: dict[str, Any],
    doc: dict[str, Any],
    stage: dict[str, Any],
    key: str,
    outcome: str,
    reason: str,
    where: dict[str, Any],
    head: str | None,
    person: str,
    by: str,
    run: dict[str, Any] | None = None,
    findings: tuple[int, int] | None = None,
    pushed: str | None = None,
    question: stage_question.Question | None = None,
    live_check: bool = False,
    design: bool = False,
) -> str:
    """Write the move: returns where the entry went. `run` is what the row keeps of the holder's run, `findings` a
    review's counts (§4.9c). A question to the person links what the read `head` holds, else what `pushed` (the
    branch's head as last fetched) holds (§4.9c *What the item holds*); `question` is the one its session wrote, None
    for the fallback."""
    count = f"{key}:{outcome}"
    record["holder"] = None
    record["answer"] = None
    went, blocked = goes(record, doc, key, outcome, where)
    if went not in flow3.FIXED:
        if sets_aside(record, doc, went, design=design, live_check=live_check):
            record["set_aside_from"] = set_aside_mark(key, reason)
        counts = record.setdefault("counts", {})
        counts[count] = int(counts.get(count, 0)) + 1
        record["moves"] = int(record.get("moves") or 0) + 1
        record["stage"] = went
        record["entered_at"] = _now()
        record["offers"] = 0
    row: dict[str, Any] = {"from": key, "outcome": outcome, "reason": reason, "by": by, "to": went, "head": head}
    if blocked is not None:
        row["blocked"] = blocked  # kept on the row, since an answer clears the record's (§4.9c)
    if findings is not None:
        row["findings"] = {"all": findings[0], "blocking": findings[1]}
    if run is not None:
        row["run"] = run
    record.setdefault("history", []).append({**row, "at": _now()})
    if went == "merge":
        record["waits"] = "merging"
        record["merging"] = {"head": head, "stage": key, "outcome": outcome}
        store.put_entry(record, f"{outcome}: merging", again=True)
    elif went == "person":
        args = (store, record, doc, stage, key, outcome, reason, where, person, blocked)
        _to_person(*args, head or pushed, question, by, design=design, live_check=live_check)
    else:
        store.put_entry(record, f"{outcome}: to {went}", again=True)
    return went


def _decided_by(facts: Facts, records: Records, tid: str, person: str, ref: str) -> bool:
    """Whether the entry at `ref`, the default branch, already waits on `person`'s decision, which a move to the person
    adopts (§4.9c *A decision already standing is adopted, never asked over*)."""
    entry = _entry_at(facts, records, tid, ref)
    decisions = ledgerboard.parse_gates(entry.get("blocked_raw"))["decisions"] if entry is not None else []
    return person.lower() in {str(w).lower() for w in decisions}


def _question(
    record: dict[str, Any],
    doc: dict[str, Any],
    key: str,
    outcome: str,
    reason: str,
    where: dict[str, Any],
    question: str | None,
    can_ask: bool,
    decided: Callable[[], bool],
    *,
    design: bool = False,
    live_check: bool = False,
) -> stage_question.Question | None:
    """The question an end that goes to the person carries, checked (§4.9c *The stage's question*), or None: the end
    goes elsewhere, its client cannot send one, or the entry already carries the person's decision. `Refused`, with
    what the session needs to write it, where there is none, and with every problem of one that fails its check."""
    went, blocked = goes(record, doc, key, outcome, where)
    if went != "person" or (question is None and (not can_ask or decided())):
        return None
    row = {"from": key, "outcome": outcome, "reason": reason, "at": _now()}
    ended = {**record, "history": [*(record.get("history") or []), row]}  # the end being made is a round as any other
    aside = aside_stages(record, doc, design=design, live_check=live_check)
    asks = stage_question.choice(ended, doc, key, outcome, where, blocked, _flow_answers(where), aside)
    if question is None:
        raise Refused(stage_question.refusal(asks))
    got, problems = stage_question.read(question, asks)
    if got is None:
        raise Refused(stage_question.refused(problems, asks))
    return got


def end(  # noqa: C901 — TD-3724
    store: StageStore,
    tid: str,
    caller: str,
    outcome: str,
    reason: str,
    doc: dict[str, Any],
    facts: Facts,
    person: str,
    records: Records | None = None,
    *,
    session: Mapping[str, Any] | None = None,
    spent: Callable[[], Any] | None = None,
    review_counts: tuple[int, int] | None = None,
    leased: bool = False,
    question: str | None = None,
    can_ask: bool = False,
    default: str = "main",
    repo: str = "",
    around: Around | None = None,
) -> dict[str, Any]:
    """Check `outcome` and write its move: `{entry, outcome, went, repeat}`, or `Refused` with nothing written.
    `leased`: the caller holds the entry's live lease, as the host agent read it, so an end on a record that is absent,
    or open with no holder and waiting on nothing, is its session's while the offer's record is still to be written,
    and is refused with *run it again* once no repeat is found (§4.9c act 5).
    `session` is the calling session record's fields (`stagerecord.SESSION_FIELDS`), `spent` reads its id's `models`
    sums for the row's `run` (§4.9c); a reading that raises, or none, leaves the row's `models` null.
    `review_counts` is a review's `(n, m)` as `counts` read them, (0, 0) where none was given.
    `question` is the text of `--question`'s file, read only where the end goes to the person, and `can_ask` whether the
    client can send one: without it such an end takes the fallback (§4.9c *The stage's question*). `default` is the
    repo's default branch, where an entry already waiting on the person is asked for none."""
    if outcome == CLOSED_UNMERGED:
        raise Refused(PR_JOB_ALONE)
    said = " ".join((reason or "").split())
    with store.locked():
        record = store.entry(tid)
        if record is None:
            raise Refused(NOT_RECORDED if leased else f"{tid} has no stage record")
        tid = str(record.get("id") or tid)  # the ledger's spelling, where the lane's normalized ref found it (TD-2422)
        if record.get("holder") != caller:
            if _repeat(record, caller, outcome, session):
                return {"entry": tid, "outcome": outcome, "went": where_now(record), "repeat": True}
            if leased and unheld(record):
                raise Refused(NOT_RECORDED)
            raise Refused("this entry is not yours")
        key = str(record["stage"])
        stage = _stage_or_none(doc, key)
        if stage is None:
            raise Refused(f"the flow has no stage {key}")
        kind = stage["does"]
        taken = (*flow3.OUTCOMES[kind], flow3.OTHER, *((CHECK_WAITS,) if kind in flow3.WRITES else ()))
        taken += (BUILD_WAITS,) if kind == "build" else ()
        if outcome in AUDIT_OUTCOMES or outcome not in taken:
            listed = ", ".join((*flow3.OUTCOMES[kind], flow3.OTHER))
            raise Refused(f"{outcome} is not an outcome of a {kind} stage: its outcomes are {listed}")
        if outcome not in NEEDS_NO_REASON and not said:
            raise Refused(f"{outcome} needs --reason")
        where = destination(stage, outcome, doc)
        # the entry's `Kind:`, read once and only where a move of this end could set its build's work aside (§4.9c
        # *A design begun after a build starts clean*): a live check is never one
        entry_kind = ""
        aside = aside_stages(record, doc)
        could = goes(record, doc, key, outcome, where)[0]
        if outcome == "design-needs-changing" or (aside and (could == "person" or could in aside)):
            entry_kind = _kind_at(facts, records or Records(), tid, default)
        design, live_check = entry_kind == "design-first", entry_kind == "live-check"
        if outcome == "design-needs-changing" and live_check:
            raise Refused(
                f"{tid} is a live check, which takes no design-needs-changing: file a new entry, `design-first` where "
                f"it needs a design, block the check by it, and end with `{CHECK_WAITS}`"
            )
        head: str | None = None
        found: tuple[int, int] | None = None  # a review's counts, on its row alone
        post: Callable[[], None] | None = None  # a review's comment, posted once nothing can refuse the end
        where_kept = records or Records()
        mark: str | None = outcome if outcome in (CHECK_WAITS, BUILD_WAITS) else None  # what a merge would mean
        hands_nothing = outcome in (flow3.OTHER, "not-needed") and kind in flow3.WRITES
        if hands_nothing and (kept := _handed_nothing(record, facts, repo)):
            record["branch"], record["pr"] = record.get("branch") or kept.branch, kept.number
            mark = _waiting_mark(facts, where_kept, around or Around(), tid, kept)
        if outcome == "work-pushed":
            pr, left = _check_pushed(record, stage, where, doc, facts, where_kept, repo)
            record["branch"], record["pr"], head = pr.branch, pr.number, pr.head
            # its merge closes the record with the entry open, and a later review's verdict leaves the mark
            record["last_step"] = pr.number if left else None
        elif outcome == CHECK_WAITS:
            pr = _check_waits(record, stage, facts, where_kept, repo)
            live_check = True  # `_check_waits` refuses every other entry
            if _read_verdict(record, pr.number):  # never merged past: the road of the stage's `work-pushed`
                where = road(doc, stage)
            record["branch"], record["pr"], head = pr.branch, pr.number, pr.head
            record["last_step"] = None
        elif outcome == BUILD_WAITS:
            pr, waits = _check_build_waits(record, stage, facts, where_kept, around or Around(), repo)
            record["branch"], record["pr"], head = pr.branch, pr.number, pr.head
            record["last_step"] = None
            where = {**where, "waits": waits, "head": head}
        elif outcome in ("ship", "changes-wanted"):
            pr, head = _check_read(record, facts, ship=outcome == "ship")
            verdict = "SHIP" if outcome == "ship" else "BLOCK"
            found = review_counts or (0, 0)
            body = _review_body(stage, caller, verdict, head, pr.files, said, found[0])
            post = functools.partial(facts.post_review, pr.number, body)
            record.setdefault("verdicts", {})[key] = {"head": head, "stage": key, "outcome": outcome, "pr": pr.number}
        asked = _question(
            record,
            doc,
            key,
            outcome,
            said,
            where,
            question,
            can_ask,
            lambda: _decided_by(facts, where_kept, tid, person, default),
            design=design,
            live_check=live_check,
        )
        if post is not None:
            post()
        # the merge of the marked pull request alone closes the record with its entry open (§4.9c *A merge the person
        # takes over*): a wait outlasts its reviews, a refused merge and a wait on the person, and only a design or
        # build stage's end writes or clears it
        if kind in flow3.WRITES:
            record["check_waits"] = record["pr"] if mark == CHECK_WAITS else None
            record["build_waits"] = record["pr"] if mark == BUILD_WAITS else None
        run = run_of(record, caller, session, _reading(spent, tid))
        pushed = facts.fetched_head(str(record["branch"])) if head is None and record.get("branch") else None
        went = _apply(
            store,
            record,
            doc,
            stage,
            key,
            outcome,
            said,
            where,
            head,
            person,
            caller,
            run,
            found,
            pushed,
            asked,
            live_check=live_check,
            design=design,
        )
    return {"entry": tid, "outcome": outcome, "went": went, "repeat": False}


def unheld(record: Mapping[str, Any]) -> bool:
    """Open, with no holder and waiting on nothing: a record an offer may be writing a holder on (§4.9c act 5)."""
    return not record.get("closed_at") and not record.get("holder") and not record.get("waits")


def _repeat(record: dict[str, Any], caller: str, outcome: str, session: Mapping[str, Any] | None) -> bool:
    """A retry of this session's own accepted end (§4.9c): the last row the home did not write is the caller's, with
    this outcome, and its `run` began with the calling session record, so an earlier run under the same id is no
    match; a row with no `run` is matched on its `by` alone."""
    rows = [r for r in record.get("history") or [] if isinstance(r, dict) and r.get("by") != HOME]
    if not rows or rows[-1].get("by") != caller or rows[-1].get("outcome") != outcome:
        return False
    run = rows[-1].get("run")
    return not isinstance(run, dict) or run.get("started") == (session or {}).get("created")


def _reading(spent: Callable[[], Any] | None, tid: str) -> Any:
    """The holder's `models` sums now, or None where there is no reader or it raised (logged, never raised)."""
    if spent is None:
        return None
    try:
        return spent()
    except Exception:
        log.warning("%s: the spend reading for its stage row failed; the row's models is null", tid, exc_info=True)
        return None


def _person_of(root: Path) -> str:
    """Who a stage of the repo at `root` asks: the first name of its `People:` line as the checkout has it, the
    ledger's in a moved repo (§4.4b *Whose question it is*) and the board's in any other."""
    try:
        readme = ledger.checkout_readme(root)
    except (OSError, UnicodeDecodeError):
        log.warning("the ledger of %s could not be read", root, exc_info=True)
        raise Refused("the repo's ledger could not be read, so who to ask is not known") from None
    if readme is not None and ledger.is_moved(readme):
        where, people = "ledger", ledgerboard.ledger_people(readme)
    else:
        where, people = "board", ledgerboard.board_people(board._board(root, workorders.board_rel(root)))
    if not people:
        raise Refused(f"the repo's {where} names no person to ask")
    return people[0]


def _given(root: Path) -> list[dict[str, Any]]:
    """The ids the home handed out for the repo at `root`, as `ids.json` keeps them by its origin."""
    from sessionorc import agent_ids, gatesweep

    url = gatesweep.origin_url(root)
    return agent_ids.given_of(agent_ids.origin_key(url)) if url else []


def call(
    *,
    root: str,
    directory: str,
    team: str | None,
    tid: str,
    caller: str,
    outcome: str,
    reason: str,
    seen: dict[str, Any] | None = None,
    session: Mapping[str, Any] | None = None,
    spent: Callable[[], Any] | None = None,
    findings: int | None = None,
    blocking: int | None = None,
    leased: bool = False,
    filing: int | None = None,
    waive: str | None = None,
    fix_pr: int | None = None,
    whose: Whose | None = None,
    question: str | None = None,
    can_ask: bool = False,
    explanation: str | None = None,
    home: str = "",
    held: str | None = None,
    claimed: Collection[str] = (),
    repos: Sequence[str] = (),
) -> dict:
    """The `stage_end` RPC's body, in a thread of the host agent: a refusal is `{refused: <the fact>}`. `seen` is a
    node session's worktree as its node read it; `root` is then the home's checkout of that repo. `tid` is the entry the
    session holds, a job's work order reference (`board:<8 hex>`, `pr:<n>`), whose outcomes `stage_job_end` takes, or
    an audit run's lease (`audit:<team>/<audit>`), whose outcomes `stage_audit_end` takes. `session` and `spent` are the
    caller's record fields and the reader of its spend, for an entry's row's `run` alone (§4.9c): an audit's and a job's
    rows carry none. `findings` and `blocking` are a review's counts (§4.9c *A review counts its findings*), checked
    here before any route, so an entry's, a job's and an audit's call refuse them alike. `leased`: the caller holds a
    live lease on `tid`, as the host agent read its claims (`_lease_holder`'s reading), for *run it again* (§4.9c act
    5). `filing` is an audit's `--filing <n>` (§4.9c *Findings worked together share an entry*, TD-3038), `waive`
    the text of its `--waive <file>` (§4.9c *Coverage*, TD-3040), and `fix_pr` its `--fix-pr` (§4.9c *An audit may fix
    the docs itself*, TD-3039); each is refused on any other session's end. `whose` is the home's word on whose a
    pull request is (`reports.outside` by its own login and hand-overs, TD-3150), a node session's read here too.
    `question` is the text of an entry's `--question <file>` and `can_ask` whether the client can send one (§4.9c *The
    stage's question*, TD-3413); an audit's and a job's end refuse it. `claimed` are the entry references the repo's
    live sessions hold, which an audit's and a filing job's end read (§4.9c *A later run adds to an open entry in
    place of filing another*). `home` is this home's id and `held` why it
    does nothing on the repo (§4.4c): an end is refused where the record is not this home's team's."""

    store = StageStore(root)
    if home:
        store.home = home  # an end may come before the homes' step has run (§4.4c)
    try:
        with store.locked():  # the flow's copy and the record read in the span of the end's write (§4.9c)
            if held:
                raise Refused(held)
            if home and (words := _not_this_homes(store, home, tid)):
                raise Refused(words)
            if home:  # what other homes' live sessions claim counts as claimed (§4.4c)
                claimed = (*claimed, *(c.ref for c in homes.elsewhere(home, homes.read(store)).claims))
            return _call(
                store,
                root,
                directory,
                team,
                tid,
                caller,
                outcome,
                reason,
                seen,
                session,
                spent,
                findings,
                blocking,
                leased,
                filing,
                waive,
                fix_pr,
                whose,
                question,
                can_ask,
                claimed,
                explanation,
                repos,
            )
    except StateMoved as e:
        return {"refused": f"{e}: run `ao stage end` again"}
    except (Refused, StateError) as e:
        return {"refused": str(e)}


def _not_this_homes(store: StageStore, home: str, tid: str) -> str | None:
    """*TD-n is <team>'s on <name> now*, where the record of `tid` is another home's team's (§4.4c *A team belongs to
    one home*): the team is read before the holder, since two homes' sessions for one stage can have the same name."""
    kind, _, rest = tid.partition(":")
    if kind == "audit":  # the lease is `audit:<team>/<audit>`
        team = rest.partition("/")[0]
    else:  # a job's reference `<seat>:<object>` is its record `<seat>-<object>`
        record = store.job(f"{kind}-{rest}") if rest else store.entry(tid)
        team = str((record or {}).get("team") or "")
    if not team:
        return None
    got = homes.whose(team, home, homes.read(store), datetime.now(UTC))
    if got.kind == homes.MINE:
        return None
    where = got.name or homes.UNLISTED_WORDS
    return f"{tid} is {team}'s on {where} now"


def _audit_cap(store: StageStore, team: str, key: str) -> flow3.Batch | None:
    """The `batch:` limit of `team`'s audit `key` in the team's flow on the state branch (TD-3038), None where it has
    none or the flow cannot be read."""
    from shiftlead import stage_audit_filing

    text = store.flow(team)
    if text is None:
        return None
    try:
        return stage_audit_filing.cap_of(repoconfig.parse_yaml(text), key)
    except yaml.YAMLError:
        return None


def _audit_list(store: StageStore, team: str, key: str) -> int | None:
    """The `list:` of `team`'s audit `key` in the team's flow on the state branch (TD-3645), None where it has none or
    the flow cannot be read."""
    from shiftlead import stage_audit_end

    audit = stage_audit_end.audit_in(_flow_doc(store, team), key)
    return flow3.list_of(audit) if audit is not None else None


def _check_list(facts: Facts, root: str, named: Sequence[str], number: int, cap: int) -> tuple[str | None, str]:
    """A `list:` audit's filing pull request read on the forge and checked (`stage_audit_filing.list_refusal`,
    TD-3645): `(why the end is refused or None, the head it read)`."""
    from shiftlead import stage_audit_filing as sf

    ledger_dir, got = _filing_of(facts, root, number)
    head = got.head if got is not None else ""
    why = sf.list_refusal(named, got, number, cap, lambda tid: facts.text_at(f"{ledger_dir}/{tid}.md", head))
    return why, head


def _filing_of(facts: Facts, root: str, number: int) -> tuple[str, Any]:
    """`(the ledger's directory, the filing pull request `number` as the forge gives it, or None)`."""
    ledger_dir = Records.of(root).ledger
    return ledger_dir, _filing(facts, ledger_dir, facts.pull_request(None, number))


def _filing(facts: Facts, ledger_dir: str, pr: PullRequest | None, *, lists: bool = False) -> Any:
    """The filing pull request `pr` as `stage_audit_filing` reads it, or None; with `lists`, the lists it changes of
    entries already on the default branch."""
    from shiftlead import stage_audit_filing as sf

    if pr is None:
        return None
    added = sf.added_entries(pr.files, ledger_dir, lambda f: facts.text_at(f, pr.base) is not None)
    changed = stage_audit_add.lists_of(pr, facts, ledger_dir) if lists else {}
    return sf.Filing(pr.number, pr.state, pr.head, pr.fork, added, not_ours(pr), changed)


def _audit_coverage(store: StageStore, team: str, key: str) -> tuple[bool, int]:
    """Whether `team`'s audit `key` has `coverage:` in the team's flow on the state branch, and its `waive-max`
    (TD-3040)."""
    from shiftlead import coverage as cov

    text = store.flow(team)
    try:
        doc = repoconfig.parse_yaml(text) if text is not None else None
    except yaml.YAMLError:
        return False, 0
    for a in (doc or {}).get("audits") or []:
        if isinstance(a, Mapping) and flow3.key_of(a.get("name")) == key:
            got = cov.config_of(a)
            return (got is not None, got.waive_max if got is not None else 0)
    return False, 0


def _findings_of(text: str | None) -> tuple[list[str], list[str]]:
    """An entry's findings' `<where>`s, and those of a `coverage goal` entry of Priority Medium."""
    from shiftlead import stage_audit_filing as sf

    if not text:
        return [], []
    wheres = []
    for line in sf.lines_of(text):
        if m := sf.FINDING.fullmatch(line.strip()):
            wheres.append(m.group("where"))
    cause = " ".join((sf.section(text, "Cause") or [""])[0].split())
    medium = re.search(r"^\*\*Priority:\*\*\s*Medium\b", text, re.MULTILINE) is not None
    return wheres, (wheres if cause == "coverage goal" and medium else [])


def _open_entries(root: str, ledger_dir: str) -> list[str]:
    """The text of each entry open at the default branch's head, as the home's checkout last fetched it: its file
    under the ledger's directory, not `archive/`. A git that cannot list or read them is a refusal to try again, never
    an answer of no open entry. The batch is read as bytes and each object decoded on its own, since git gives its
    size in bytes."""
    branch = board.default_branch(Path(root))
    ref = f"refs/remotes/origin/{branch}"
    unread = Refused("the ledger at the default branch's head could not be read: try again")
    try:
        cp = subprocess.run(
            ["git", "-C", root, "ls-tree", "--name-only", ref, f"{ledger_dir}/"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
        if cp.returncode != 0:
            raise unread
        names = [n for n in cp.stdout.splitlines() if re.fullmatch(".*/" + entryid.FILE_FROM_1, n)]
        if not names:
            return []
        got = subprocess.run(
            ["git", "-C", root, "cat-file", "--batch"],
            input="".join(f"{ref}:{n}\n" for n in names).encode(),
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise unread from None
    if got.returncode != 0:
        raise unread
    out, at, data = [], 0, got.stdout
    while at < len(data):
        end = data.find(b"\n", at)
        if end < 0:
            raise unread
        parts = data[at:end].split()
        at = end + 1
        if len(parts) != 3 or not parts[2].isdigit():  # `<name> missing`: not there, so not open
            continue
        size = int(parts[2])
        if at + size > len(data):
            raise unread
        out.append(data[at : at + size].decode("utf-8", errors="replace"))
        at += size + 1
    return out


def _read_findings(
    facts: Facts,
    root: str,
    store: StageStore,
    named: list[str] | tuple[str, ...] | Any,
    filing: int | None,
    head: str | None,
) -> tuple[list[str], set[str], str | None]:
    """What the coverage check reads (§4.9c *Coverage*, TD-3040): the findings' `<where>`s of the entries the run
    names (at its filing pull request's head), of those open at the default branch's head, and of those a `filing`
    job's pull request adds or adds lines to; the tools a `coverage goal` entry of Priority Medium names, of the
    entries the run names and those open at the default branch's head alone (a `filing` job's entries count for
    uncovered lines, never a goal); the filing pull request's body."""
    from shiftlead import stage_audit_filing as sf

    ledger_dir = Records.of(root).ledger
    texts: list[str | None] = []
    if head:
        texts += [facts.text_at(f"{ledger_dir}/{tid}.md", head) for tid in named]
    texts += _open_entries(root, ledger_dir)
    goal_texts = len(texts)
    for job in store.jobs().values():
        if job.get("kind") != "filing" or job.get("closed_at"):
            continue
        try:
            number = int(str(job.get("object") or ""))
        except ValueError:
            continue
        pr = facts.pull_request(None, number)
        if pr is None or pr.state != "OPEN":
            continue
        added = sf.added_entries(pr.files, ledger_dir, lambda f, b=pr.base: facts.text_at(f, b) is not None)
        longer = stage_audit_add.grown(stage_audit_add.lists_of(pr, facts, ledger_dir))
        texts += [facts.text_at(f"{ledger_dir}/{tid}.md", pr.head) for tid in (*added, *longer)]
    wheres: list[str] = []
    goals: set[str] = set()
    for i, t in enumerate(texts):
        w, g = _findings_of(t)
        wheres += w
        if i < goal_texts:
            goals.update(g)
    body = None
    if filing is not None and isinstance(facts, ForgeFacts):
        body = str(json.loads(facts._gh("pr", "view", str(filing), "--json", "body")).get("body") or "")
    return wheres, goals, body


def _check_filing(  # noqa: C901 — TD-3724
    facts: Facts,
    root: str,
    store: StageStore,
    named: Sequence[str],
    number: int,
    run: Mapping[str, Any],
    cap: flow3.Batch,
    mine: Collection[str],
    claimed: Collection[str],
) -> tuple[str | None, str]:
    """The filing pull request `number` read on the forge and checked (`stage_audit_filing.refusal`, TD-3038): `(why
    the end is refused or None, the head it read)`. Each file is read at that head; a `#<n>` cause against the run's
    range, `read_from` to its base, in the home's checkout."""
    from shiftlead import stage_audit_filing as sf

    ledger_dir = Records.of(root).ledger
    pr = facts.pull_request(None, number)
    got = _filing(facts, ledger_dir, pr, lists=True)
    head = got.head if got is not None else ""
    repo = Path(root).name
    texts: dict[str, str | None] = {}

    def at(path: str) -> str | None:
        if path not in texts:
            texts[path] = facts.text_at(path, head)
        return texts[path]

    def merged() -> set[int] | None:
        start, base = run.get("read_from"), run.get("base")
        if not start or not base:
            return None
        try:
            cp = subprocess.run(
                ["git", "-C", root, "log", "--first-parent", "--format=%s", f"{start}..{base}"],
                capture_output=True,
                text=True,
                timeout=GIT_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return sf.merged_in(cp.stdout.splitlines()) if cp.returncode == 0 else None

    def closed(tid: str) -> str | None:  # the entry as the default branch holds it, read afresh
        text = facts.text_at(f"{ledger_dir}/{tid}.md", pr.base) if pr is not None else None
        return stage_audit_add.cannot_add(tid, text, store.entry(tid), claimed, repo)

    def standing() -> list[tuple[str, str]]:
        records, out = store.entries(), []
        for text in _open_entries(root, ledger_dir):
            found = ledgerboard.entries(text)
            if len(found) != 1:
                continue
            tid = found[0]["id"]
            if not stage_audit_add.cannot_add(tid, text, records.get(tid), claimed, repo):
                out.append((tid, text))
        return out

    def kind_of(tid: str) -> str | None:
        if got is None or tid not in got.lists or pr is None:
            return None
        return findings.group_kind(facts.text_at(f"{ledger_dir}/{tid}.md", pr.base))

    why = sf.refusal(
        named,
        got,
        number,
        cap,
        lambda tid: at(f"{ledger_dir}/{tid}.md"),
        at,
        merged,
        mine,
        closed,
        standing,
        kind_of,
    )
    return why, head


def _explainer(
    store: StageStore,
    root: str,
    tid: str,
    caller: str,
    outcome: str,
    reason: str,
    explanation: str | None,
    others: tuple[object, ...],
) -> dict | None:
    """The explainer's end, and the refusal of it from any other session; None where neither is so. Its session holds
    the question's reference (§4.9i, TD-4167); `others` are the flags of an entry's and an audit's end."""
    from shiftlead import stage_explain_end  # it imports this module

    if stage_explain_end.is_ref(tid):
        if any(x is not None for x in others):
            return {"refused": "the explainer's end takes `--explanation` or `--reason` alone"}
        return stage_explain_end.end(store, root, tid, caller, outcome, reason, explanation)
    if explanation is not None or outcome == stage_explain_end.EXPLAINED:
        return {"refused": "`explained` and `--explanation` are the explainer's alone: this session explains nothing"}
    return None


def _call(
    store: StageStore,
    root: str,
    directory: str,
    team: str | None,
    tid: str,
    caller: str,
    outcome: str,
    reason: str,
    seen: dict[str, Any] | None,
    session: Mapping[str, Any] | None,
    spent: Callable[[], Any] | None,
    findings: int | None,
    blocking: int | None,
    leased: bool = False,
    filing: int | None = None,
    waive: str | None = None,
    fix_pr: int | None = None,
    whose: Whose | None = None,
    question: str | None = None,
    can_ask: bool = False,
    claimed: Collection[str] = (),
    explanation: str | None = None,
    repos: Sequence[str] = (),
) -> dict:
    from shiftlead import stage_audit_end, stage_job_end  # each imports this module

    theirs = (question, waive, filing, fix_pr)
    got = _explainer(store, root, tid, caller, outcome, reason, explanation, theirs)
    if got is not None:
        return got

    found = counts(outcome, findings, blocking)
    # a moved repo's answer job holds its entry's `TD-n`, told from an entry's stage by the job's record (§4.4b)
    job = stage_job_end.is_ref(tid) or stage_job_end.answer_ref(store, tid, caller, leased)
    if question is not None and (stage_audit_end.is_ref(tid) or job):
        return {"refused": "`--question` is an entry's: an audit's and a job's end take none"}
    facts = ForgeFacts(directory, whose) if seen is None else NodeFacts(root, seen, whose)
    if stage_audit_end.is_ref(tid):  # an audit run's session holds the run's lease, not an entry (TD-2053)
        return stage_audit_end.end_audit(
            store,
            tid,
            caller,
            outcome,
            reason,
            team=team,
            given=lambda: _given(Path(root)),
            leased=leased,
            filing=filing,
            cap=lambda owner, key: _audit_cap(store, owner, key),
            check_filing=lambda named, n, run, cap, mine: _check_filing(
                facts, root, store, named, n, run, cap, mine, claimed
            ),
            listed=lambda owner, key: _audit_list(store, owner, key),
            check_list=lambda named, n, cap: _check_list(facts, root, named, n, cap),
            waive=waive,
            coverage_of=lambda owner, key: _audit_coverage(store, owner, key),
            read_findings=lambda named, n, head: _read_findings(facts, root, store, named, n, head),
            fix_pr=fix_pr,
            doc=_flow_doc(store, team),
            repo=Path(root).name,
            facts=facts,
        )
    if waive is not None:
        return {"refused": "`--waive` is an audit's, under `coverage:`"}
    if filing is not None:
        return {"refused": "`--filing` is an audit's, ended with `findings-filed`"}
    if fix_pr is not None:
        return {"refused": "`--fix-pr` is an audit's, taken with `findings-filed`: this session holds no audit run"}
    text = store.flow(team) if team else None
    if text is None:
        return {"refused": f"team {team} has no flow on the state branch"}
    try:
        doc = repoconfig.parse_yaml(text)
    except yaml.YAMLError:  # a stored flow edited by hand into bad YAML is a refusal, not a failed call (TD-2150)
        return {"refused": f"team {team}'s flow on the state branch cannot be read"}
    if job:  # a built-in seat's job session holds its work order, not an entry (TD-2053)
        return stage_job_end.end_job(
            store,
            tid,
            caller,
            outcome,
            reason,
            doc,
            facts,
            board=stage_job_end.board_dir(root),
            review_counts=found,
            leased=leased,
            given=lambda: _given(Path(root)),
            ledger_dir=Records.of(root).ledger,
            filing=workorders.filing_paths(root),
            begun=stage_audit_add.merge_check(store, root, lambda: claimed, facts),
        )
    return end(
        store,
        tid,
        caller,
        outcome,
        reason,
        doc,
        facts,
        _person_of(Path(root)),
        Records.of(root),
        session=session,
        spent=spent,
        review_counts=found,
        leased=leased,
        question=question,
        can_ask=can_ask,
        default=board.default_branch(Path(root)),
        repo=Path(root).name,
        around=Around(
            tuple(dict.fromkeys((root, *repos))),
            root,
            Records.of(root).ledger,
            f"refs/remotes/origin/{board.default_branch(Path(root))}",
        ),
    )


def _flow_doc(store: StageStore, team: str | None) -> Mapping[str, Any] | None:
    """The team's flow as its copy on the state branch reads, for an audit's `fixes:`; None where it cannot be read."""
    text = store.flow(team) if team else None
    try:
        doc = repoconfig.parse_yaml(text) if text is not None else None
    except yaml.YAMLError:
        return None
    return doc if isinstance(doc, Mapping) else None


def show(*, root: str, tid: str, closed: bool = False) -> dict[str, Any]:
    """The `stage_show` RPC's body: the entry's record, or `{refused: …}`; with `closed`, `{entry, closed: [...]}`, its
    closed copies in the order of their `closed_at` (§4.7 `ao stage show --closed`)."""
    try:
        if closed:
            store = StageStore(root)
            with store.reading():  # both spellings' copies of one tip (§4.9c *The records are read once*)
                got = store.closed(tid)
                if not got and entryid.ID_RE.fullmatch(tid):  # a lane's padded ref, the copies under the ledger's
                    got = store.closed(entryid.short(tid))  # spelling (TD-2422)
            return {"entry": tid, "closed": got}
        record = StageStore(root).entry(tid)
    except (StateError, ValueError) as e:
        return {"refused": str(e)}
    return record if record is not None else {"refused": f"{tid} has no stage record"}
