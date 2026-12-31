"""What the tick's wiring fetches for an entry's `EntryFacts` (design §4.9c *The home acts only where no session will*,
TD-2051).

`ledger_read` reads the ledger and its archive once at a ref, and `entry_on` takes one entry's standing and own text
from that read. `kept_ledger` keeps such a read and its index from one pass to the next, until the ref or the ledger's
path moves. `protected_at` reads the repo's protected files from `.shiftlead.yml` at a ref, and `files_at` a pull
request's changed files at the head the caller read. `facts_on` takes one entry's `EntryFacts` from what the pass read
once. Each answers None where it could not read, which is no reading: above all a failed read of the protected files
or of a pull request's files never passes a review, and a holder whose sessions were not read is never read as gone.
Nothing calls this yet, and none of it writes anything.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import cached_property
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, NamedTuple

import yaml

from sessionorc import agent_common, entryid, held, ledger, ledgerboard, mail, naming, reports, workorders
from sessionorc.models import Session, is_live
from shiftlead import flow3, flow_added, repoconfig, stage_audit
from shiftlead.stage_read import (
    EntryFacts,
    EntryLedger,
    LedgerIndex,
    held_on,
    index_ledger,
    ledger_on,
    only_when_protected,
    renumbered_on,
    rows_for,
)
from shiftlead.stage_size import Limits
from shiftlead.stage_work import RowIndex
from shiftlead.statebranch import NOWHERE, Elsewhere

TD_ID = re.compile(entryid.ID_ASCII)


class LedgerRead(NamedTuple):
    rel: str
    text: str
    archive: str | None
    file: Callable[[str], str | None]


class KeptLedger(NamedTuple):
    """One read of the ledger and its index, kept while the commit and the path it was asked at stand. `read` holds no
    archive: its `archive` is None and its `file` answers the open entries' own files alone, so it is only ever asked
    with `index`, which was made from both."""

    commit: str
    asked: str  # the ledger's path as it was asked for
    read: LedgerRead
    index: LedgerIndex


class EntryOn(NamedTuple):
    ledger: EntryLedger | None = None
    renumbered_to: str | None = None
    text: str | None = None


def ledger_read(root: Path | str, rel: str, ref: str) -> LedgerRead | None:
    """The ledger named `rel` and its archive at `ref`, either layout. None: the tree cannot be read, the ledger is not
    there, its archive is there and could not be read, or it is faulted, whose files may not be read as they say."""
    got = _read_listed(root, rel, ref)
    return got[0] if got is not None else None


def _read_listed(root: Path | str, rel: str, ref: str) -> tuple[LedgerRead, ledgerboard.Ls] | None:
    """`ledger_read`'s answer and the listing of the tree it was read from."""
    io = ledger.git_io(root, ref, under=ledger.common_parent(rel), rel=rel)  # both layouts sit in that directory
    if io is None:
        return None
    path, text, archive, faults = ledger.read_pair(rel, io)
    if faults or text is None or (archive is None and _archive_unread(path, io[0])):
        return None
    return LedgerRead(path, text, archive, io[1]), io[0]


def _archive_unread(path: str, ls: ledgerboard.Ls) -> bool:
    """Whether the ledger at `path`, read with no archive, has one in the tree, so it is the read that failed. A
    directory's failed read is a fault instead, and is refused as one."""
    if not path.endswith(".md"):
        return False
    archive = ledger.archive_path(path)
    return PurePosixPath(archive).name in (ls(ledger.common_parent(archive)) or ())


def kept_ledger(root: Path | str, rel: str, ref: str, kept: KeptLedger | None) -> KeptLedger | None:
    """The ledger named `rel` at the commit `ref` names now: `kept` where it was read at that commit and path, else
    read afresh at the commit, so that a file or a renumbering asked for later is of the same tree (§4.4 *A stage pass
    uses again what has not moved*). None: the ref or the ledger could not be read, which is never kept."""
    commit = (ledger._git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") or "").strip()
    if not commit:
        return None
    if kept is not None and (kept.commit, kept.asked) == (commit, rel):
        return kept
    got = _read_listed(root, rel, commit)
    if got is None:
        return None
    read, ls = got
    index = index_ledger(read.text, read.archive)
    return KeptLedger(commit, rel, _open_alone(read, ls), index)


def _open_alone(read: LedgerRead, ls: ledgerboard.Ls) -> LedgerRead:
    """`read` with the archive's text and files let go, and `git_io`'s cache that holds them: the ledger's text and the
    open entries' own files, those in its directory itself."""
    own: dict[str, str] = {}
    for name in () if read.rel.endswith(".md") else ls(read.rel) or ():
        path = f"{read.rel}/{name}"
        if entryid.FILE_RE.fullmatch(name) and (text := read.file(path)) is not None:
            own[path] = text
    return LedgerRead(read.rel, read.text, None, own.get)


def entry_text(text: str, tid: str) -> str | None:
    """The one entry of the ledger's `text` whose id has `tid`'s number, from its heading to the next `## ` heading, or
    None. Comments are left out, as `ledgerboard.entries` reads them, so a commented-out template is no entry."""
    text = ledgerboard.COMMENT_RE.sub("", text)
    n = ledgerboard._num(tid)
    for m in ledgerboard.HEADING_RE.finditer(text):
        if ledgerboard._num(m.group(1)) == n:
            nxt = ledgerboard.SECTION_RE.search(text, m.end())
            return text[m.start() : nxt.start() if nxt else len(text)]
    return None


def entry_on(root: Path | str, ref: str, read: LedgerRead, tid: str, index: LedgerIndex | None = None) -> EntryOn:
    """Where `tid` stands in `read`, taken at `ref`: open with its own text, archived, or renumbered. An entry in
    neither file and not renumbered is the empty answer, no reading of it this pass."""
    standing = ledger_on(tid, read.text, read.archive, index)
    names = tuple(dict.fromkeys((tid, entryid.norm(tid))))  # a file's name may be padded, the id not
    if standing is None:
        return EntryOn(renumbered_to=next(filter(None, (renumbered_on(root, ref, read.rel, n) for n in names)), None))
    if standing.entry != "open":
        return EntryOn(standing)
    # a directory's entry is its whole file, so a `## ` line in a code fence cannot cut its Log off
    files = () if read.rel.endswith(".md") else (read.file(f"{read.rel}/{n}.md") for n in names)
    own = next((t for t in files if t is not None), None)
    return EntryOn(standing, text=own if own is not None else entry_text(read.text, tid))


def _repo_file_at(
    root: Path | str, ref: str, path: str = repoconfig.FILE, *, regular: bool = False
) -> tuple[bool, str | None]:
    """The file `path`, `.shiftlead.yml` by default, at `ref`: whether git answered, and its text, None where the tree
    holds no such file. With `regular`, for a brief, a directory and a link are none. `.shiftlead.yml` is read without
    it: a link there reads as its target's name, which is no mapping, so `protected_at` keeps its review."""
    listed = ledger._git(root, "ls-tree", "--full-tree", ref, "--", path)
    if listed is None or not listed.strip() or (regular and not listed.startswith("100")):  # a link's mode is 120000
        return listed is not None, None
    text = ledger._git(root, "show", f"{ref}:{path}")
    return text is not None, text


def repo_flows_at(root: Path | str, ref: str) -> flow3.RepoFlows | None:
    """What the repo sets of the built-in flows' audits at `ref`, `.shiftlead.yml`'s `flows:` (§4.9c *A repo sets a
    built-in flow's audits without copying it*, TD-3160). None: git could not read it, which is neither no settings (no
    file there, or no key) nor wrong ones. The briefs of the audits it adds are read with it (TD-4124)."""
    read, text = _repo_file_at(root, ref)
    if not read:
        return None
    got = flow3.repo_flows(text)
    texts: dict[str, str | None] = {}
    for path in flow_added.wanted(got.value):
        read, texts[path] = _repo_file_at(root, ref, path, regular=True)
        if not read:
            return None
    return replace(got, briefs=texts)


def protected_at(root: Path | str, ref: str) -> list[str] | None:
    """The repo's protected files, `.shiftlead.yml`'s `held:` at `ref`. Empty: the tree was read and holds no such file
    or no such key. None: it could not be read or is not valid, so an `only-when` stage keeps its review. This reads the
    file itself because `held.repo_key` answers an unreadable file with an empty list."""
    read, text = _repo_file_at(root, ref)
    if not read:
        return None
    if text is None:
        return []
    try:
        return repoconfig.held_for(repoconfig.load_text(text, root)) or []
    except ValueError:
        return None


def pushed_branches(root: Path | str) -> frozenset[str] | None:
    """The branches pushed to the repo's origin now, by one `git ls-remote --heads` (never the remote-tracking refs,
    which keep a branch deleted since the last pruning fetch). None: origin could not be read."""
    out = ledger._git(root, "ls-remote", "--heads", "origin", timeout=20.0)
    if out is None:
        return None
    names = (ln.split("\t", 1)[1] for ln in out.splitlines() if "\t" in ln)
    return frozenset(n.removeprefix("refs/heads/") for n in names if n.startswith("refs/heads/"))


def carries_branch(records: Mapping[str, Any]) -> bool:
    """Whether a closed record carries a branch, so `carried_on` may read the pushed branches this pass."""
    return any(
        isinstance(r, Mapping)
        and r.get("closed_at")
        and isinstance(r.get("carried"), Mapping)
        and r["carried"].get("branch")
        for r in records.values()
    )


def files_at(root: Path | str, pr: int, head: str | None) -> list[str] | None:
    """Pull request `pr`'s changed files, where its head is still `head` after they were read, so the list is that
    commit's. None: no head, a failed read, or a push or a close meanwhile."""
    if not head:
        return None
    files = held.paged_files(root, pr)
    if isinstance(files, str):
        return None
    row = reports.pr_state_row(root, pr)
    return files if row is not None and row.get("state") == "open" and row.get("head") == head else None


def rows_of(
    prs: Mapping[str, Any] | None,
    wanted: Iterable[int],
    read_one: Callable[[int], Mapping[str, Any] | None],
) -> tuple[Mapping[str, Any], ...] | None:
    """The repo's rows from its pull request reading, for `RepoFacts.rows`. None: no reading, or one whose last read
    failed and so still holds old rows. The `recent` read comes after the `open` one, so its merges and closes come
    first; its open rows come last, since they lack the fork and filing marks only the `open` read carries."""
    if not isinstance(prs, Mapping) or "error" in prs:
        return None
    opened, recent = prs.get("open") or [], prs.get("recent") or []
    return rows_for(([r for r in recent if r.get("state") != "open"], opened, recent), wanted, read_one)


def merging_prs(records: Iterable[Any]) -> list[int]:
    """The pull requests of the open records, an entry's or a job's, that wait on the home's merge, in order."""
    return sorted(
        {
            r["pr"]
            for r in records
            if isinstance(r, Mapping)
            and not r.get("closed_at")
            and r.get("waits") == "merging"
            and isinstance(r.get("pr"), int)
            and not isinstance(r["pr"], bool)
        }
    )


def with_merging(  # noqa: C901 — TD-3724
    prs: Mapping[str, Any] | None,
    records: Iterable[Any],
    read_one: Callable[[int], Mapping[str, Any] | None],
    fetch: Callable[[], bool],
    shut: Mapping[int, Mapping[str, Any]] | None = None,
) -> tuple[Mapping[str, Any] | None, dict[int, dict[str, Any]]]:
    """The repo's pull request reading with each `merging` record's pull request read again by its number (TD-2579),
    and the rows so read merged or closed that the pass keeps (`shut`, by number, the last pass's given back).
    The reading can be minutes old, so a pull request the home merged on an earlier pass would still read open and
    its gate run again, failing on its `worktree` row. A row read merged or closed goes ahead of the reading's, so
    Reconcile sees it before the gate is asked, and the default branch is fetched (`fetch`) so the ledger is read with
    that merge in it, never as an entry its merge left open. It is kept, and goes ahead of the reading on every pass,
    while the reading still shows that pull request open: once Reconcile has closed the record no read by number is
    made, and the stale open row would offer its object again. A row read open gives the reading's open rows of it the
    head read then (TD-2772): the reading can predate a push the stage's end saw, and its older head would refuse the
    merge. One that could not be read leaves the reading's row with no head, so its merge has no reading this pass
    rather than a gate on a pull request that may have merged. None: the fetch failed, so the pass has no reading of
    the repo's pull requests (the rows it read are not kept, so the next pass reads and fetches again)."""
    kept = {int(n): dict(r) for n, r in (shut or {}).items()}
    if not isinstance(prs, Mapping) or "error" in prs:
        return prs, kept
    opened, recent = list(prs.get("open") or []), list(prs.get("recent") or [])
    shown = {r.get("number") for r in (*opened, *recent) if isinstance(r, Mapping) and r.get("state") == "open"}
    kept = {n: r for n, r in kept.items() if n in shown}  # the reading has caught up with the rest
    fresh: dict[int, dict[str, Any]] = {}
    unread: set[int] = set()
    heads: dict[int, str] = {}  # a pull request read open by its number: the head it has now
    for number in merging_prs(records):
        if number in kept:
            continue
        row = read_one(number)
        if row is None or row.get("number") != number:
            unread.add(number)
        elif row.get("state") in ("merged", "closed"):
            fresh[number] = dict(row)
        elif row.get("state") == "open":
            heads[number] = str(row.get("head") or "")
    if fresh and not fetch():
        return None, kept
    ahead = {**kept, **fresh}
    kept.update((n, r) for n, r in fresh.items() if n in shown)
    blind = unread & shown
    moved = {n: h for n, h in heads.items() if n in shown}
    if not ahead and not blind and not moved:
        return prs, kept

    def row_of(r: Any) -> Any:
        if isinstance(r, Mapping) and r.get("state") == "open":
            if r.get("number") in blind:
                return {**r, "head": None}
            if r.get("number") in moved and r.get("head") != moved[r["number"]]:
                return {**r, "head": moved[r["number"]] or None}
        return r

    opened = [row_of(r) for r in opened if not (isinstance(r, Mapping) and r.get("number") in ahead)]
    recent = [row_of(r) for r in recent if not (isinstance(r, Mapping) and r.get("number") in ahead)]
    return {**prs, "open": opened, "recent": [*(dict(r) for r in ahead.values()), *recent]}, kept


def teams_on(read: LedgerRead) -> tuple[str, ...]:
    """The teams the repo's ledger declares on its `Fields:` line (design §4.9d): `RepoFacts.teams`, what an entry's
    `Team:` line is read against, where no homes' files were read (§4.4c reads the homes' teams instead). A repo with
    one team declares none, so no entry of it can read as moved."""
    return ledger.declared_teams(read.text)


def over_line(host_teams: Mapping[str, Any] | None, team: str) -> bool:
    """Whether `team` is over its line on open pull requests (design §6 *Balance*), read from the home's `host` record
    as the claim's refusal reads it. While it holds the pass offers no entry without a stage record (`holds_new`, §4.9d
    *Holds new work*), whose claim would be refused; an entry already in a stage carries on, since a stage session's
    claim on the one entry its lane names passes the line."""
    rec = (host_teams or {}).get(team)
    mark = rec.get("balance") if isinstance(rec, Mapping) else None
    return isinstance(mark, Mapping) and bool(mark.get("crossed"))


class TeamFlow(NamedTuple):
    """The flow a team's records are read against this pass. `doc` is what runs, `was` the copy it replaces where the
    two differ, `put` the text to store as the team's copy once the pass has read its records, and `problems` why the
    flow in use is the last good copy rather than the current flow. `text` is `doc`'s own text, the current flow's or
    the kept copy's, which an offer hashes (§4.9c *The flow's content hash*)."""

    doc: Mapping[str, Any]
    was: Mapping[str, Any] | None = None
    put: str | None = None
    problems: tuple[str, ...] = ()
    text: str | None = None


def flow_doc_of(text: str | None) -> Mapping[str, Any] | None:
    """A flow's text as its document, or None where it is empty or does not read as a mapping."""
    if not text:
        return None
    try:
        doc = repoconfig.parse_yaml(text)
    except (yaml.YAMLError, ValueError, RecursionError):  # a file nested past the parser's depth is unreadable too
        return None
    return doc if isinstance(doc, Mapping) else None


def team_flow(current: str | None, problems: Collection[str], kept: str | None) -> TeamFlow | None:
    """Which flow runs (design §4.9c: *A flow that stops passing its check keeps its last good version in use*).
    `current` is the team's flow as read now (None: unreadable), `problems` its check's, and `kept` the team's copy on
    the state branch. A passing flow runs and is to replace the copy; any other runs the copy, with the problems to
    tell the person. None: neither can run, so the team's entries have no reading this pass."""
    doc = None if problems else flow_doc_of(current)
    if doc is not None:
        same = current == kept
        return TeamFlow(doc, None if same else flow_doc_of(kept), None if same else current, text=current)
    last = flow_doc_of(kept)
    if last is None:
        return None
    return TeamFlow(last, problems=tuple(problems) or ("the flow could not be read",), text=kept)


class SessionsRead(NamedTuple):
    sessions: Mapping[str, Session]
    read_nodes: frozenset[str]
    open_asks: frozenset[str]


def sessions_read(graph: Mapping[str, Session], snapshotted: Collection[str]) -> SessionsRead:
    """`RepoFacts`' sessions from the home's graph, whose keys are the addresses a holder is written in. `snapshotted`
    are the nodes whose link is up and has delivered its whole snapshot since it came up: a link just up holds no
    records yet, and a link down holds old ones, so neither says a session is gone. An open ask or steer in a session's
    outbox is a wait of its own, which keeps it from reading as silent (design §4.9c act 4)."""
    waits = frozenset(address for address, s in graph.items() if any(e.open for e in s.outbox))
    return SessionsRead(graph, frozenset(snapshotted), waits)


def _in_checkout(s: Session, node: str, paths: Collection[str]) -> bool:
    """Whether `s` works in one of `paths`. A node's path means nothing here, so only the home's is resolved."""
    if not s.repo:
        return False
    if node:
        return os.path.normpath(s.repo) in {os.path.normpath(p) for p in paths}
    try:
        return Path(s.repo).resolve() in {Path(p).resolve() for p in paths}
    except (OSError, ValueError, RuntimeError):  # a symlink loop raises RuntimeError on 3.12
        return False


def held_read(
    rows: Iterable[Mapping[str, Any]],
    read: SessionsRead,
    checkouts: Mapping[str, Collection[str]],
    *,
    local: str,
    there: Elsewhere = NOWHERE,
    repo: str = "",
) -> frozenset[int] | None:
    """`RepoFacts.held`: the open pull requests a live session of this repo holds. `checkouts` are the repo's paths by
    node, the home's under `""` or its name `local`, since one path can be another repo on another machine. None: a
    node with a checkout of the repo was not read, so a session there may hold any of them and none can be offered as
    nobody's. One another home's live session holds (`there`, of the repo `repo`, §4.4c *A claim no team made*) is
    held too."""
    rows = tuple(rows)
    where: dict[str, list[str]] = {}
    for node, paths in checkouts.items():
        where.setdefault("" if node == local else node, []).extend(paths)
    if any(node and node not in read.read_nodes for node in where):
        return None
    records = [
        s
        for address, s in read.sessions.items()
        if _in_checkout(s, node := naming.qualify(address, local=local).partition("@")[2], where.get(node, ()))
    ]
    theirs = {r["number"] for r in rows if isinstance(r.get("number"), int) and there.holds_pr(r, repo)}
    return held_on([dict(r) for r in rows], records) | theirs


def looks_alone(s: Session) -> bool:
    """Whether every question of its own a session has open is a look of a **build** stage's session (design §4.9c act
    5, *a build stage's look aside*, TD-2562): such a session does not wait for its look's answer, so its look holds no
    rest; it is closed at its rest with the look open, and the look is orphaned and read by a job (§4.10 *A build
    stage's look is read by a job*). Read from its own outbox: any other open question, and a look of a session of any
    other kind, still holds the rest (TD-2574)."""
    opens = [e for e in s.outbox if e.open]
    return s.stage == "build" and bool(opens) and all(e.shots for e in opens)


class Stranded(NamedTuple):
    """`seen`: the sessions that read as stranded this pass, kept for the next pass's `before`. `end`: those that also
    did on the pass before, which are the ones to end. `finished`: the sessions that read as finished this pass
    (TD-2489), each with its idle stamp (`idle_stamp`), kept for the next pass's `rested`; unlike a stranded one, a
    finished one holds no entry back from an offer, since it has reported its part over. `over`: the finished ones
    that stood at the same stamp on the pass before, which are the ones to close. The two are never one list: a session
    stranded on one pass and finished on the next has read idle once (TD-2574)."""

    seen: tuple[str, ...] = ()
    end: tuple[str, ...] = ()
    finished: Mapping[str, str] = MappingProxyType({})
    over: tuple[str, ...] = ()
    # the ended sessions of the team no open record names (§4.9c act 5, TD-2679), each True where it reads finished,
    # kept for the next pass's `ended_before`; `close`: those also in it, which are the ones to close
    ended: Mapping[str, bool] = MappingProxyType({})
    close: tuple[str, ...] = ()
    # every holder the pass read (§4.4 *What the stage passes tell it*, TD-3025): the open records' holders and the
    # other holders, after `naming.qualify`, and the bare ids a twice-lost record's ended run names
    named: frozenset[str] = frozenset()


# a `scraped` idle of a finished session is believed this long after it began: no hook comes to confirm one that is over
SCRAPED_REST = timedelta(minutes=30)


def idle_stamp(s: Any) -> str:
    """When `s`'s idle stretch began, as one text that moves whenever it takes a turn, or a subagent or a background
    shell of its own ends (`agent_common.idle_from`'s three times). A `Session` or the view a `get` answers."""
    read = s.get if isinstance(s, Mapping) else lambda k: getattr(s, k, None)
    return "|".join(str(read(k) or "") for k in ("since", "subagent_at", "shells_at"))


def stranded(
    read: SessionsRead,
    records: Mapping[str, Mapping[str, Any]],
    team: str,
    doc: Mapping[str, Any],
    *,
    local: str,
    before: Collection[str] = (),
    rested: Mapping[str, str] | None = None,
    now: datetime | None = None,
    holders: Collection[str] = (),
    lost: Collection[str] = (),
    ended_before: Collection[str] = (),
) -> Stranded:
    """The live sessions of `team`'s stages that no open record names and that have not reported their stage over: left
    by a crash between a start and its record, or by an end that failed (design §4.9c act 5). Each holds its stage's
    name, so the entry could be offered to nobody until it is ended. `read` must be taken before `records`, and
    `records` under the store's lock, or a session an offer has just started reads as stranded. `ao stage end` clears
    the holder before it marks the claim done, so one reading proves nothing: only a session also in `before`, the
    last pass's `seen`, is to be ended. A session on a node not read is left alone.

    A session of the team whose one lane ref has a progress row and none of them `claimed` (done or dropped) has
    reported its part over, a stage's, a job's or an audit's: it is **finished**, and is closed once it has rested, from
    one pass to the next, at one idle stretch, since its tool may stay at its prompt after its last command, as Claude
    Code does (TD-2489). It rests while it reads `idle` (a `scraped` one once it is `SCRAPED_REST` old), runs no
    subagent and no background shell of its own and has no question of its own open (TD-2574), a build stage's look
    aside (`looks_alone`, TD-2562). `rested` is the last pass's `finished`; `now` is the time a live shell or
    subagent is read at, the clock where none is given.

    An **ended** session of the team that no open record names is closed too (TD-2679): `exited`, unattended, no seat,
    not superseded, suspended or `moving`, that the pass started (`started_by_pass`, read from its name and lane alone)
    or that reads finished. `holders` are the other open records' holders (each open job record's, each audit run's),
    and `lost` the bare ids a stage record waiting on the person after a second loss names (`lost_ids`), whose ended
    sessions on any host wait with that question. `ended_before` is the last pass's `ended`: only a session in both
    is to be closed. An ended one is never in `seen`, so it holds no entry back from an offer."""
    now = now or datetime.now(UTC)
    keys = {flow3.key_of(st.get("name")) for st in doc.get("stages") or [] if isinstance(st, Mapping)}
    named = {
        naming.qualify(str(r["holder"]), local=local)
        for r in records.values()
        if r.get("holder") and not r.get("closed_at")
    } | {naming.qualify(str(h), local=local) for h in holders if h}
    lost_ids = {str(i) for i in lost if i}
    out: list[str] = []
    done: dict[str, str] = {}
    ended: dict[str, bool] = {}
    for address, s in read.sessions.items():
        at = naming.qualify(address, local=local)
        node = at.partition("@")[2]
        if at in named or (node and node not in read.read_nodes):
            continue
        if s.state == "exited" and at.partition("@")[0] not in lost_ids:
            how = _ended_how(s, team, doc, read.sessions)
            if how is not None:
                ended[address] = how
            continue
        if s.team != team or s.seat is not None or not s.unattended or not is_live(s):
            continue
        ref = str(s.lane[0]) if len(s.lane) == 1 else ""
        rows = [p for p in s.progress if ref and p.ref == ref]
        if rows and not any(p.status == "claimed" for p in rows):
            if (
                s.state == "idle"
                and (s.confidence != "scraped" or (now - (agent_common.idle_from(s) or now)) > SCRAPED_REST)
                and not (address in read.open_asks and not looks_alone(s))
                and not agent_common.on_its_own(s, now)
            ):
                done[address] = idle_stamp(s)
            continue
        tid = ref
        # the lane holds the normalized ref (TD-008), the name the ledger's spelling (build-td-8) (TD-2422)
        spelt = set(entryid.name_forms(tid)) if TD_ID.fullmatch(tid) else set()
        if not spelt or s.name not in {f"{k}-{t}" for k in keys for t in spelt}:
            continue
        if not any(p.ref == tid and p.status != "claimed" for p in s.progress):
            out.append(address)
    was = rested or {}
    return Stranded(
        tuple(out),
        tuple(a for a in out if a in before),
        done,
        tuple(a for a, at in done.items() if was.get(a) == at),
        ended,
        tuple(a for a in ended if a in ended_before),
        frozenset(named | lost_ids),
    )


def _finished_ref(s: Session) -> bool:
    """Whether `s` has reported its part over: one lane ref with a progress row and none of them `claimed`."""
    ref = str(s.lane[0]) if len(s.lane) == 1 else ""
    rows = [p for p in s.progress if ref and p.ref == ref]
    return bool(rows) and not any(p.status == "claimed" for p in rows)


def _ended_how(s: Session, team: str, doc: Mapping[str, Any], graph: Mapping[str, Session]) -> bool | None:
    """Whether the ended session `s` is one of `team`'s for the pass to close once nothing names it (§4.9c act 5,
    TD-2679): True where it reads finished, False where only its name and lane say the pass started it, None where it
    is neither or not the pass's to close."""
    if (
        s.state != "exited"
        or s.team != team
        or s.seat is not None
        or not s.unattended
        or s.superseded_by
        or s.suspended
        or s.moving
    ):
        return None
    if _finished_ref(s):
        return True
    if mail.by_person(s, graph) or not started_by_pass(s.name, list(s.lane), team, doc):
        return None
    return False


def _key_form(key: str) -> bool:
    """Whether `key` is in the form `flow3.key_of` writes: not empty, lower case, no space."""
    return bool(key) and key == flow3.key_of(key) and not any(c.isspace() for c in key)


def started_by_pass(name: str, lane: list[Any], team: str, doc: Mapping[str, Any]) -> bool:
    """Whether a session's `name` and `lane` are those the stage pass gives a session it starts (§4.9c act 5,
    TD-2679), each a pattern, never a look-up in the flow's present stages, so a stage since renamed still matches: a
    stage's `<key>-td-<n>` whose one lane ref is that entry, `n` in the stranded test's spellings; a job's `job-<key>`
    or its review's `<stage key>-job-<key>` whose one lane ref is that work order (`board:<id>`, `pr:<n>`); an audit's
    `audit-<team>-<audit>` for an audit `doc` names, whose one lane ref is `audit:<team>/<audit>`."""
    if len(lane) != 1 or not name:
        return False
    ref = str(lane[0])
    if TD_ID.fullmatch(ref):
        return any(name.endswith(f"-{t}") and _key_form(name[: -len(t) - 1]) for t in entryid.name_forms(ref))
    if ref.startswith(workorders.PREFIX) or ref.startswith(workorders.PR_PREFIX):
        prefix, _, obj = ref.partition(":")
        key = f"{prefix}-{obj}"
        if name == f"job-{key}":
            return True
        stage = name[: -len(f"-job-{key}")] if name.endswith(f"-job-{key}") else ""
        return _key_form(stage)
    if ref.startswith("explain:"):
        return name == f"job-explain-{ref.removeprefix('explain:').lower()}"
    if ref.startswith(stage_audit.LEASE_PREFIX):
        for a in doc.get("audits") or []:
            if not isinstance(a, Mapping):
                continue
            audit = flow3.key_of(a.get("name"))
            if ref == stage_audit.lease_ref(team, audit) and name == f"audit-{flow3.key_of(team)}-{audit}":
                return True
    return False


def lost_ids(records: Mapping[str, Mapping[str, Any]]) -> set[str]:
    """The bare session ids that open stage records waiting on the person after a second loss name in their last
    `lost` row's `run` (§4.9c act 5, TD-2679): the ended sessions of each wait with that question."""
    out: set[str] = set()
    for r in records.values():
        if r.get("closed_at") or r.get("holder") or not (r.get("intent") or r.get("waits") == "person"):
            continue
        rows = [h for h in r.get("history") or [] if isinstance(h, Mapping) and h.get("outcome") == "lost"]
        if rows and rows[-1].get("reason") == "to-person" and isinstance(rows[-1].get("run"), Mapping):
            sid = rows[-1]["run"].get("session")
            if sid:
                out.add(str(sid).split("@", 1)[0])
    return out


@dataclass(frozen=True)
class RepoFacts:
    """What the tick's pass read once for a team of a repo, for `facts_on` to take each entry's part of.

    `sessions` are the records by the address a stage record's holder is written in, and `read_nodes` the nodes whose
    sessions were read this pass, so a node nobody reached is never read as its session gone. `open_asks` are the
    addresses with an open ask of their own, `merging` the entries whose merge is in flight, and `was` the flow the
    team's records were written under, read before its copy is replaced. `held` is `held_read`'s, None where it could
    not be known, and `jobs` the pull requests an open job record names.
    `may_start` is whether the team may start a session; `limits` its numbers (§4.9d *Sessions at once*),
    from which the pass works out each entry's `within_size`, and None where the caller gives none, so `within_size`
    is taken as given. `gates` False: the repo reads unserved, so no `merging` record's gate is run (TD-2936).
    """

    root: Path | str
    ref: str
    read: LedgerRead
    person: str
    team: str
    now: datetime
    doc: Mapping[str, Any]
    entries: tuple[dict[str, Any], ...] = ()
    teams: Collection[str] = ()
    rows: tuple[Mapping[str, Any], ...] = ()
    held: Collection[int] | None = ()
    jobs: Collection[int] = ()
    branches: Collection[str] = ()
    protected: Collection[str] | None = None
    sessions: Mapping[str, Session] | None = None
    read_nodes: Collection[str] = ()
    open_asks: Collection[str] = ()
    merging: Collection[str] = ()
    was: Mapping[str, Any] | None = None
    may_start: bool = False
    within_size: bool = False
    limits: Limits | None = None
    holds_new: bool = False
    named: Callable[[str], Mapping[str, Any] | None] | None = None  # another flow's doc by its name, for a switch
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None  # the hosts' full disk spells (§4.6, TD-3460)
    held_off: frozenset[str] = frozenset()  # live checks left for another home to offer (§4.4c, TD-3958, TD-4141)
    flow_text: str | None = None  # `doc`'s own text (`TeamFlow.text`), which an offer hashes
    gates: bool = True
    seen_by: SessionsRead | None = None  # the sessions as read, one address each, with the repo's `checkouts` by node
    checkouts: Mapping[str, Collection[str]] | None = None
    local: str = ""
    there: Elsewhere = NOWHERE  # what the other homes' live sessions hold (§4.4c *A claim no team made*)
    ledger_index: LedgerIndex | None = None  # `read`'s own, given where `read` is a kept one

    @cached_property
    def index(self) -> LedgerIndex:
        """`read`'s entries, parsed once for every entry of the pass (TD-2576)."""
        return index_ledger(self.read.text, self.read.archive) if self.ledger_index is None else self.ledger_index

    @cached_property
    def row_index(self) -> RowIndex:
        """`rows`, indexed once for every entry of the pass."""
        return RowIndex(self.rows)

    @cached_property
    def entry_rows(self) -> Mapping[int, dict[str, Any]]:
        """`entries` by number, made once."""
        return _by_entry(self.entries)


def judged_files(
    root: Path | str,
    record: Mapping[str, Any],
    doc: Mapping[str, Any],
    rows: Iterable[Mapping[str, Any]],
    protected: Collection[str] | None,
) -> tuple[str | None, list[str] | None]:
    """The head and files an `only-when` stage is judged on, for an entry's record or a job's. Nothing is asked of the
    forge for any other record."""
    if protected is None or not record.get("pr") or not only_when_protected(record, doc):
        return None, None
    row = next((r for r in rows if r.get("number") == record["pr"]), None)
    head = row.get("head") if row is not None and row.get("state") == "open" else None
    return (head, files_at(root, record["pr"], head)) if head else (None, None)


def _by_entry(entries: Iterable[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """The repo's entry rows by number, the first of each. A work order's row is no entry's, whatever its id."""
    out: dict[int, dict[str, Any]] = {}
    for e in entries:
        if not e.get("work_order") and TD_ID.fullmatch(str(e.get("id"))):
            out.setdefault(ledgerboard._num(str(e["id"])), e)
    return out


def _row_of(rows: Mapping[int, dict[str, Any]], tid: str) -> dict[str, Any] | None:
    """`tid`'s row of `_by_entry`'s, by number since a file's id may be padded."""
    return rows.get(ledgerboard._num(tid))


def _written_under(repo: RepoFacts, name: Any) -> Mapping[str, Any] | None:
    """The flow a record was written under, where the pass can read it: the team's replaced copy where it bears the
    record's flow name, else, after a switch, the flow of that name as found now (§4.9d *The flow pick and a switch*),
    so a stage whose key the new flow keeps under another kind still reads as gone. None: the record is on the flow
    that runs, or its flow is no longer found, and a key the flow has reads as known."""
    if not isinstance(name, str) or not name:
        return None
    if repo.was is not None and repo.was.get("name") == name:
        return repo.was
    if repo.named is None or name == repo.doc.get("name"):
        return None
    return repo.named(name)


def facts_on(repo: RepoFacts, tid: str, record: Mapping[str, Any] | None) -> EntryFacts | None:
    """`tid`'s `EntryFacts` from the pass's reads. None: its holder's sessions could not be read (`sessions` None, or
    its node unread), so its absence says nothing, and reading it as gone would offer a live session's entry again. Also
    None for an entry with no live record while `held` is unknown, since its pull request may be a live session's."""
    live = record if record is not None and not record.get("closed_at") else None
    holder = str(live.get("holder") or "") if live else ""
    _, at, node = holder.partition("@")
    if holder and (repo.sessions is None or (at and node not in repo.read_nodes)):
        return None
    if live is None and repo.held is None:
        return None
    on = entry_on(repo.root, repo.ref, repo.read, tid, repo.index)
    row = _row_of(repo.entry_rows, tid)
    read_at, files = judged_files(repo.root, live, repo.doc, repo.rows, repo.protected) if live else (None, None)
    marked = bool(live and live.get("set_aside_from"))
    written_under = live.get("flow") if live else None
    return EntryFacts(
        tid=tid,
        person=repo.person,
        team=repo.team,
        now=repo.now,
        doc=repo.doc,
        repo=Path(repo.root).name,
        ledger=on.ledger,
        renumbered_to=on.renumbered_to,
        text=on.text,
        entry=row,
        named=str(row.get("team") or "") or None if row else None,
        teams=repo.teams,
        rows=repo.rows,
        index=repo.row_index,
        held=repo.held or (),
        jobs=repo.jobs,
        branches=repo.branches,
        was=_written_under(repo, written_under),
        session=repo.sessions.get(holder) if holder and repo.sessions is not None else None,
        open_ask=bool(holder) and holder in repo.open_asks,
        read_at=read_at,
        files=files,
        protected=repo.protected,
        merge_running=tid in repo.merging,
        may_start=repo.may_start,
        within_size=repo.within_size,
        holds_new=repo.holds_new,
        disk_full=repo.disk_full,
        flow_text=repo.flow_text,
        gates=repo.gates,
        build_live=marked and build_live(repo, tid),
        holds=_holds(repo) if marked else None,
        claimed_elsewhere=repo.there.claimed(tid, Path(repo.root).name),
    )


def _holds(repo: RepoFacts) -> Callable[[Iterable[Mapping[str, Any]]], frozenset[int] | None] | None:
    """`EntryFacts.holds`: `held_read` over rows the act reads itself, by this pass's sessions."""
    read, checkouts, local = repo.seen_by, repo.checkouts, repo.local
    if read is None or checkouts is None:
        return None
    return lambda rows: held_read(rows, read, checkouts, local=local, there=repo.there, repo=Path(repo.root).name)


def build_live(repo: RepoFacts, tid: str) -> bool:
    """Whether a live session of a build stage of `tid` remains, or a node with a checkout of the repo, which may hold
    one, is unread (§4.9c *The build's session has gone first*). Also True where the sessions were not read."""
    read, checkouts, local = repo.seen_by, repo.checkouts, repo.local
    if read is None or checkouts is None:
        return True
    where: dict[str, list[str]] = {}
    for node, paths in checkouts.items():
        where.setdefault("" if node == local else node, []).extend(paths)
    if any(node and node not in read.read_nodes for node in where):
        return True
    n = ledgerboard._num(tid)
    for address, s in read.sessions.items():
        node = naming.qualify(address, local=local).partition("@")[2]
        if s.stage != "build" or not is_live(s) or not _in_checkout(s, node, where.get(node, ())):
            continue
        if any(TD_ID.fullmatch(str(x)) and ledgerboard._num(str(x)) == n for x in s.lane):
            return True
    return False
