"""One repo's pass over its audits, act 6 of the tick (design §4.9c *Audits start on a clock*, TD-2053).

For each started team and each audit its flow lists, `audit_pass` reads the audit's run record (`StageStore.audit`,
keyed by the team and the audit's key), reads its holder as an entry's is (`stage_read.holder_on`, on the run's lease
`audit:<team>/<audit>`) and, for a `merged-pull-requests` clock, the count since the run's base, and takes the one act
`stage_audit.choose` names. `make` writes it under the store's lock after a fresh read still chooses it:

- **start**: a fresh session of the audit (`AuditReach.start`) holds the run, with its claim on the lease, and the
  record is written as the run starts (`stage_audit.started`), its base the default branch's head then;
- **offer-again**: a lost, silent or stopped run is offered once more, its start and base standing
  (`stage_audit.again`);
- **rest**: lost again, the run ends as `lost` with its clock afresh from now and the head (`stage_audit.rested`).

The old holder, still running (silent, or its lease lapsed) or `exited`, is ended before either, since a run's
session always takes the same name (`stage_audit_start.name_of`) and an ended one is named by nothing once the run moves
on (TD-2679); one already gone or `closed` is not ended again. At a rest the person is told with one
note, which is the caller's: a step whose act is `rest` and whose write was made says so (`AuditStep.tell`), as
`RepoPass.tell` does of a flow.

What reaches the world is an `AuditReach`, so one audit's failure is that audit's. The pull requests merged since a
base are counted as the default branch's first-parent commits after it (`merged_since`): each squash or merge of a
pull request is one, and so is a rare push straight to it; an audit with `touching:` counts only those that change a
file its globs take (§4.9c *An audit counts the merges that touch its paths*, TD-3037).

A run reads from its record's `read_from` to its base (TD-3037): a start carries the last record's, works one out for a
record kept before it was (the newest read run's base in the state branch's history, `stage_audit.read_from_in`), and
for a first run takes the default branch's first-parent commit a day before its base (`AuditReach.day_before`). While
no run holds the lease or is being measured, the record's `handed` pull requests are read on the forge
(`AuditReach.pr_state`) and a closed one gives its range back (`stage_audit.handed_back`), telling nobody.

An audit with `list:` has the repo's clock (§4.9c *An audit looks for work that earns too little*, TD-3645): a start
is chosen from the record under its key, of any team, started last (`_listed`), waits while the repo's default branch is
younger than the clock's span where there is none, and while that record's last list is open (`list_open`); it carries
that record's `ends` on, less a list whose filing pull request closed unmerged. A run lost after another team's run
of the audit has started is ended on its record, not offered again (`stage_audit.superseded`).

A run's `findings-filed`, `nothing-found` and `other` are `ao stage end`'s (`stage_audit_end`). A run starts only while
its team is started (`stage_start.team_started`, TD-2065).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sessionorc import gitinfo
from sessionorc.models import Session, is_ended
from shiftlead import audit_globs, code_size, coverage, flow3, stage_audit
from shiftlead.stage_acts import cannot_nudge
from shiftlead.stage_audit import AuditAct, AuditReading
from shiftlead.stage_make import CREATE_MOVED, MOVED, Made
from shiftlead.stage_read import holder_on
from shiftlead.stage_size import Limits, Room
from shiftlead.stage_start import NoRoom, NotStarted, Nudge, nudge_holder
from shiftlead.stagerecord import StageStore, StateError, StateMoved

log = logging.getLogger(__name__)
STATE_EVERY = 300.0  # an open handed pull request's state is read at most this often, in seconds
_STATES: dict[tuple[str, int], tuple[float, str]] = {}  # (checkout, number) → (when read, its state)

# how a run's last session went, as told()'s `came`
CAME = {
    "lost": "lost",
    "silent": "silent",
    "stopped": "stopped",
    "never-took": "lost before its first turn",
    "killed": "killed by the machine",
    "full-disk": "stopped by a full temporary disk",
}


@dataclass(frozen=True)
class AuditReach:
    """How an audit's act reaches the world. `start(team, audit, base, came, freed=False)` starts the run's session
    and returns its address, or None — `freed` where an offer again's end freed its live holder's place, and `NoRoom`
    raised where the start is held for room (§4.9 *Room on a host*, TD-2512); `claim(holder, ref)` writes the holder's
    claim on the run's lease and returns why it was refused, or None; `end(holder)` ends a session and says whether it
    was live; `head()` is the default branch's head (None: not read); `merged_since(base)` the pull requests merged
    since `base` that change a file `touching` takes (None or empty: every one; the count None: not read); `look(team)`,
    a start's second look once its session is created, says what moved of the team's flow pick, its flow as read now
    and its copy of its flow, or None (§4.9c act 5); None reads none. The start is given `read_from=`, the commit the
    run reads from. `day_before(base)` is the default branch's first-parent commit a day before `base` (None: not
    read); `pr_state(n)` a pull request's state on the forge, `MERGED`, `CLOSED` or `OPEN` (None: not read); `older(a,
    b)` whether `a` is an ancestor of `b` (None: not read). `gate`, `land` and `reread` are the repo's merge gate, its
    merge and a pull request's open head (`stage_merge`'s), with which an accepted filing pull request is merged
    (`land_filing`, TD-3038). `measure(team, key, audit, record)` begins the measure of a run under `coverage:` in a
    thread of its own, and `other(team, key, run, reason)` ends a run `other` before any session, with the home's board
    line (§4.9c *Coverage*, TD-3040); `close_fix(branch, why)` closes the pull request open from a run's fix branch,
    with a comment `why`, and deletes the branch (§4.9c *A fix pull request its run does not hand on*, TD-3039). Each
    left out reads nothing. The start is given `started_at=` too, the run record's start, which names the run's fix
    branch. `born()` is when the default branch's first commit was made and `entry_open(tid)` whether an entry is open
    on it (False: archived; None: not read, or found nowhere), both read for a `list:` audit alone, whose start is given
    `listed=`, `{last, ends}` (TD-3645). `size(base, read_from, cfg)` reads the code's size (§4.9c *The home
    measures the code's size*, TD-3675) and raises where it cannot; a start under `size:` is given `size=`, the
    figures or `{"unread": <why>}`."""

    start: Callable[..., str | None]
    claim: Callable[[str, str], str | None]
    end: Callable[[str], Any]
    head: Callable[[], str | None]
    merged_since: Callable[..., int | None]
    look: Callable[[str], str | None] | None = None
    day_before: Callable[[str], str | None] | None = None
    pr_state: Callable[[int], str | None] | None = None
    older: Callable[[str, str], bool | None] | None = None
    gate: Callable[[int, str], Mapping[str, Any] | None] | None = None
    land: Callable[[int, str], str | None] | None = None
    reread: Callable[[int], str | None] | None = None
    measure: Callable[[str, str, Mapping[str, Any], Mapping[str, Any]], Any] | None = None
    other: Callable[[str, str, Mapping[str, Any], str], Any] | None = None
    close_fix: Callable[[str, str], Any] | None = None
    size: Callable[[str, str | None, code_size.Config], Mapping[str, Any]] | None = None
    nudge: Nudge | None = None  # a line to a holder at rest (§4.9c act 4, TD-3459); None: none
    begun: Callable[[int], str | None] | None = None  # why a filing is not to be merged (`stage_audit_add`, TD-4408)
    born: Callable[[], datetime | None] | None = None
    entry_open: Callable[[str], bool | None] | None = None


@dataclass(frozen=True)
class AuditFacts:
    """What the pass read for a repo's audits: the time, the sessions by address of the nodes in `read_nodes` and
    `open_asks` those with an open ask of their own (`stage_pass.addressed`), the repo's started teams and each one's
    flow in force (`docs`), whether a session may start (`may_start`), and each team's numbers (`limits`, §4.9d
    *Sessions at once*): a team named there starts an audit only while it has room under its limit."""

    now: datetime
    sessions: Mapping[str, Session] = field(default_factory=dict)
    read_nodes: Collection[str] = ()
    open_asks: Collection[str] = ()
    started: Collection[str] = ()
    docs: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    may_start: bool = False
    limits: Mapping[str, Limits] = field(default_factory=dict)
    agent_start: str = ""  # the host agent's own start, which a measure's `measure_by` names (TD-3040)
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None  # the hosts' full disk spells (§4.6, TD-3461)
    # whether a team is not on this home's list (another home's, or one no home lists), and the audits another home
    # runs, by key, with its name (§4.4c, TD-3958)
    foreign: Callable[[str], bool] | None = None  # None: no homes' files read, so every team is this home's
    left: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AuditStep:
    """What one audit's turn did. `read`: False where the audit had no reading this pass (its holder's node not read).
    `tell`: the run rested at its second loss, for the person to be told once."""

    team: str
    audit: str
    read: bool = True
    act: AuditAct | None = None
    made: Made | None = None
    unended: str | None = None

    @property
    def tell(self) -> bool:
        return self.act is not None and self.act.name == "rest" and self.made is not None and self.made.made


def merged_since(root: Path | str, ref: str, timeout: float = 10.0) -> Callable[..., int | None]:
    """`AuditReach.merged_since` read from the repo's own refs: the first-parent commits of `ref` after `base`, only
    those that change a file `touching` takes where it has globs (`git rev-list --count --first-parent <base>..<ref> --
    <pathspecs>`, TD-3037). A base `ref` does not reach (rewritten away) is no count."""

    def count(base: str, touching: Sequence[str] | None = None) -> int | None:
        if gitinfo._git(root, "merge-base", "--is-ancestor", base, ref, timeout=timeout) is None:
            return None
        specs = ["--", *audit_globs.pathspecs(touching)] if touching else []
        out = gitinfo._git(root, "rev-list", "--count", "--first-parent", f"{base}..{ref}", *specs, timeout=timeout)
        return int(out.strip()) if out and out.strip().isdigit() else None

    return count


def day_before(root: Path | str, timeout: float = 10.0) -> Callable[[str], str | None]:
    """`AuditReach.day_before`: the first-parent commit at or before a day ahead of `base`'s committer time, or the
    first-parent history's first commit where the branch is younger than that."""

    def before(base: str) -> str | None:
        at = gitinfo._git(root, "log", "-1", "--format=%ct", base, timeout=timeout)
        if not at or not at.strip().isdigit():
            return None
        then = int(at.strip()) - stage_audit.DAY_BEFORE
        out = gitinfo._git(root, "rev-list", "-1", "--first-parent", f"--before={then}", base, timeout=timeout)
        if out and out.strip():
            return out.strip()
        out = gitinfo._git(root, "rev-list", "--first-parent", "--max-parents=0", base, timeout=timeout)
        return out.split()[-1] if out and out.split() else None

    return before


def pr_state(root: Path | str, every: float = STATE_EVERY) -> Callable[[int], str | None]:
    """`AuditReach.pr_state`: a pull request's state on the repo's forge, as `gh` gives it from its checkout. An open
    one is read at most once every `every` seconds across passes (its last reading kept in `_STATES`), so a handed
    pull request left open costs one `gh` call each few minutes, not each pass (TD-3038's Log); a merged or closed one
    stays so and is kept as read."""

    def state(number: int) -> str | None:
        from shiftlead.stage_end import ForgeFacts, Refused  # the forge's reader; read only for a handed pull request

        key = (str(root), number)
        kept = _STATES.get(key)
        if kept is not None and (kept[1] != "OPEN" or time.monotonic() - kept[0] < every):
            return kept[1]
        try:
            pr = ForgeFacts(root).pull_request(None, number)
        except Refused:
            return None
        got = pr.state if pr is not None else None
        if got is not None:
            _STATES[key] = (time.monotonic(), got)
        return got

    return state


def close_fix(root: Path | str) -> Callable[[str, str], bool]:
    """`AuditReach.close_fix`: the pull request open from `branch`, if one is, closed with the comment `why` and its
    branch deleted. Says whether one was closed."""

    def close(branch: str, why: str) -> bool:
        from shiftlead.stage_end import ForgeFacts  # the forge's reader; read only for a run with a fix branch

        facts = ForgeFacts(root)
        pr = facts.pull_request(branch, None)
        if pr is None or pr.fork or pr.state != "OPEN" or pr.branch != branch:
            return False
        facts.close_pull_request(pr.number, why, pr.branch)
        return True

    return close


def older(root: Path | str, timeout: float = 10.0) -> Callable[[str, str], bool | None]:
    """`AuditReach.older`: whether commit `a` is an ancestor of `b` (None: either could not be read)."""

    def is_older(a: str, b: str) -> bool | None:
        for c in (a, b):
            if gitinfo._git(root, "cat-file", "-e", f"{c}^{{commit}}", timeout=timeout) is None:
                return None
        return gitinfo._git(root, "merge-base", "--is-ancestor", a, b, timeout=timeout) is not None

    return is_older


def born(root: Path | str, ref: str, timeout: float = 10.0) -> Callable[[], datetime | None]:
    """`AuditReach.born`: the committer time of the first commit of `ref`'s first-parent history."""

    def first() -> datetime | None:
        out = gitinfo._git(root, "log", "--first-parent", "--max-parents=0", "--format=%ct", ref, timeout=timeout)
        at = out.split() if out else []
        return datetime.fromtimestamp(int(at[-1]), UTC) if at and at[-1].isdigit() else None

    return first


def entry_open(root: Path | str, ref: str, ledger: str, timeout: float = 10.0) -> Callable[[str], bool | None]:
    """`AuditReach.entry_open`: True where `ref` holds the entry's file in the ledger's directory, False where its
    archive does, None where neither could be read."""

    def is_open(tid: str) -> bool | None:
        folder = ledger.rstrip("/")
        for path, got in ((f"{folder}/{tid}.md", True), (f"{folder}/archive/{tid}.md", False)):
            if gitinfo._git(root, "cat-file", "-e", f"{ref}:{path}", timeout=timeout) is not None:
                return got
        return None

    return is_open


def head_of(root: Path | str, ref: str, timeout: float = 10.0) -> Callable[[], str | None]:
    """`AuditReach.head`: the commit `ref` names now."""

    def head() -> str | None:
        out = gitinfo._git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", timeout=timeout)
        return out.strip() or None if out else None

    return head


def _session(f: AuditFacts, holder: str) -> tuple[bool, Session | None]:
    """Whether `holder`'s node was read, and its session (None: gone)."""
    _, at, node = holder.partition("@")
    if at and node not in f.read_nodes:
        return False, None
    return True, f.sessions.get(holder)


def reading_on(
    team: str,
    key: str,
    run: Mapping[str, Any] | None,
    every: stage_audit.Clock | None,
    f: AuditFacts,
    reach: AuditReach,
    touching: Sequence[str] | None = None,
    audit: Mapping[str, Any] | None = None,
) -> AuditReading | None:
    """The audit's `AuditReading`. None: its holder's node was not read. The count is read only where it can decide a
    start: a `merged-pull-requests` clock, and a run with a base and no holder; with `touching`, only the merges that
    change a file it takes."""
    may_start = f.may_start and team in f.started
    holder = None
    if run and (h := str(run.get("holder") or "")):
        read, s = _session(f, h)
        if not read:
            return None
        holder = holder_on(s, stage_audit.lease_ref(team, key), f.now, open_ask=h in f.open_asks, disk_full=f.disk_full)
    count = None
    if run and not run.get("holder") and every is not None and every.unit == "merged-pull-requests" and run.get("base"):
        count = reach.merged_since(str(run["base"]), touching_of(touching))
    cfg = coverage.config_of(audit)
    return AuditReading(
        holder=holder,
        merged_since=count,
        may_start=may_start,
        measures=cfg is not None,
        agent_start=f.agent_start,
        measure_bound=float(cfg.timeout) if cfg is not None else 0.0,
    )


def touching_of(raw: Any) -> list[str] | None:
    """An audit's `touching:` globs where it has a list of them, else None: every merge counts."""
    return [str(g) for g in raw] if isinstance(raw, list) and raw else None


def _records(store: StageStore, key: str) -> dict[str, dict[str, Any]]:
    """The records the audit `key` has under the repo's teams, by team."""
    return {t: r for (t, k), r in store.audits().items() if k == key}


def list_open(
    end: Mapping[str, Any] | None,
    pr_state: Callable[[int], str | None] | None,
    entry_open: Callable[[str], bool | None] | None,
) -> bool | str | None:
    """Whether the list a `list:` audit's last end named is still before the person (§4.9c *When it starts*, TD-3645):
    True while its filing pull request is open or its entry is open in the ledger, False once it is archived or the end
    named none, `"unfiled"` where the pull request closed unmerged, None where it could not be read."""
    if not end or not end.get("entry"):
        return False
    try:
        if (pr := stage_audit._pr_of(end)) is not None:
            state = pr_state(pr) if pr_state is not None else None
            if state == "CLOSED":
                return "unfiled"
            if state != "MERGED":
                return True if state == "OPEN" else None
        return entry_open(str(end["entry"])) if entry_open is not None else None
    except Exception:  # noqa: BLE001 — not read is a wait, never a start beside an open list
        log.exception("whether the list %s is open could not be read", end.get("entry"))
        return None


def last_run(
    store: StageStore, team: str, key: str, run: Mapping[str, Any] | None, f: AuditFacts
) -> tuple[Mapping[str, Any] | None, bool]:
    """`run`, the team's own record, as a start reads it, and the team whose run under way holds the start, "" for none
    (§4.4c *An audit goes on from its last run*): the newest by `started_at` of it and the records under the same key of
    every team not on this home's list. A run of this team under way, or measured and not started, is its own."""
    if run and (
        run.get("holder") or stage_audit.measuring(run) or (run.get("measure") == "done" and not run.get("ended"))
    ):
        return run, ""
    if f.foreign is None:
        return run, ""
    theirs = {t: r for t, r in _records(store, key).items() if t != team and f.foreign(t)}
    newest = stage_audit.newest([*theirs.values(), *([run] if run else [])])
    if newest is None or newest is run:
        return run, ""
    owner = next(t for t, r in theirs.items() if r is newest)
    return stage_audit.carried(run, newest), owner if stage_audit.under_way(newest, f.now) else ""


def repo_newest(
    records: Mapping[str, Mapping[str, Any]], team: str, f: AuditFacts
) -> tuple[str, Mapping[str, Any]] | None:
    """Of a `list:` audit's `records` by team, the one started last and its team, as `team` reads it (§4.9c *When it
    starts*, TD-3645): another team's holder holds it only while that team is started or its session still runs, so
    without either its record is given with no holder. None with no record."""
    run = stage_audit.newest(records.values())
    if run is None:
        return None
    owner = next(t for t, v in records.items() if v is run)
    held = str(run.get("holder") or "")
    if owner != team and f.foreign is not None and f.foreign(owner):
        # its session is another home's to see: it holds the run for 24 hours from its start, whatever is read here
        run = (
            {**run, "holder": held or "another home"} if stage_audit.under_way(run, f.now) else {**run, "holder": None}
        )
    elif held and owner != team and owner not in f.started:
        read, session = _session(f, held)
        if read and (session is None or is_ended(session.state)):
            run = {**run, "holder": None}
    return owner, run


def _listed(
    store: StageStore, team: str, key: str, s: AuditReading, every: stage_audit.Clock, f: AuditFacts, r: AuditReach
) -> AuditReading:
    """`s` with what decides a `list:` audit's start (TD-3645): the repo's newest record under its key, the default
    branch's first commit where there is none, and, once the clock has come round, whether its last list is open. A
    list whose filing pull request closed unmerged is dropped from that record's `ends` here. Another team's holder
    holds the run while that team is started or its session still runs."""
    records = _records(store, key)
    newest = repo_newest(records, team, f)
    if newest is None:
        born_at = r.born() if r.born is not None else None
        return replace(s, listed=True, born=born_at)
    owner, run = newest
    s = replace(s, listed=True, repo_run=run)
    if not (s.may_start and s.within_size and not run.get("holder") and stage_audit.due(run, every, s, f.now)):
        return s
    ends = run.get("ends") or []
    got = list_open(ends[-1] if ends else None, r.pr_state, r.entry_open)
    if got != "unfiled":
        return replace(s, list_open=got)
    if owner != team and f.foreign is not None and f.foreign(owner):  # not this home's record to write (§4.4c)
        return replace(s, list_open=False, repo_run=stage_audit.without_end(run, ends[-1]))
    with store.locked():
        current = store.audit(owner, key)
        if current != records[owner]:  # moved since it was read: the next pass reads it again
            return s
        dropped_end = stage_audit.without_end(current, ends[-1])
        store.put_audit(owner, key, dropped_end, again=owner == team)
    return replace(s, list_open=False, repo_run=dropped_end)


def _read_from(
    store: StageStore, team: str, key: str, prior: Mapping[str, Any] | None, base: str, r: AuditReach
) -> str | None:
    """The commit a run starting at `base` reads from (§4.9c, TD-3037): the last record's `read_from`; for a record kept
    before it was, the base of the newest run in its history that read its range; else, and for a first run, the
    default branch's first-parent commit a day before `base`. None where none could be read: the run is told its base
    alone."""
    if got := stage_audit.read_from_of(prior):
        return got
    if prior is not None:
        try:
            if got := stage_audit.read_from_in(store.audit_versions(team, key)):
                return got
        except (StateError, ValueError):
            log.exception("the history of audit %s/%s could not be read", team, key)
    if r.day_before is None:
        return None
    try:
        return r.day_before(base)
    except Exception:  # noqa: BLE001 — a range not read is the run's to say, never its start's failure
        log.exception("the commit a day before %s could not be read", base)
        return None


def give_back(store: StageStore, team: str, key: str, run: Mapping[str, Any] | None, r: AuditReach) -> dict | None:
    """Read the record's `handed` pull requests on the forge and write what `stage_audit.handed_back` makes of them,
    while no run holds the lease or is being measured (§4.9c *A handed-on pull request closed unmerged gives its range
    back*, TD-3037). Returns the record as it now stands where it was written, else None. Nobody is told."""
    if not run or not run.get("handed") or run.get("holder") or stage_audit.measuring(run) or r.pr_state is None:
        return None
    states: dict[int, str | None] = {}
    for item in run["handed"]:
        pr = stage_audit._pr_of(item)
        if pr is None or pr in states:
            continue
        try:
            states[pr] = r.pr_state(pr)
        except Exception:  # noqa: BLE001 — a pull request not read waits for a pass that reads it
            log.exception("pull request #%s of audit %s/%s could not be read", pr, team, key)
            states[pr] = None
    older = r.older or (lambda _a, _b: None)
    if (now := stage_audit.handed_back(run, states, older)) is None:
        return None
    with store.locked():
        if store.audit(team, key) != run:  # moved since it was read: the next pass reads it again
            return None
        store.put_audit(team, key, now, again=True)
    return now


def land_filing(  # noqa: C901 — TD-3724
    store: StageStore, team: str, key: str, run: Mapping[str, Any] | None, r: AuditReach, now: datetime
) -> dict | None:
    """Merge the run's accepted filing pull request by the merge gate's steps at `filing_head` (§4.9c *Findings worked
    together share an entry*, TD-3038): the gate's script, then cadence step 5's merge (`stage_merge.
    gate_and_land`). It passes and merges: `merged`. A refusal of any cause (a row failed, a conflict, a head moved, the
    pull request no longer open): `refused`. No reading leaves the mark for the next pass; past an hour since the end
    marked it, `unread`. Each end but `merged` leaves the pull request to the seat for pull requests nobody holds, as a
    `filing` order past §4.4's bounds. Returns the record as written, or None where nothing was."""
    pr = stage_audit.filing_merging(run)
    if run is None or pr is None or r.gate is None or r.land is None:
        return None
    head = str(run.get("filing_head") or "")

    def unread(why: str) -> dict | None:
        if not stage_audit.filing_unread_long(run, now):
            log.info("audit %s/%s: the filing pull request #%s had no reading (%s); tried again", team, key, pr, why)
            return None
        return _write_filing(store, team, key, run, "unread", f"no reading for an hour: {why}", now)

    def refused(why: str) -> dict | None:
        return _write_filing(store, team, key, run, "refused", why, now)

    if not head:
        return refused("the record names no head the end read")
    if r.reread is not None:
        try:
            now_head = r.reread(pr)
        except Exception:  # noqa: BLE001 — a read that cannot run is no reading, whatever it raised
            return unread("the pull request could not be read")
        if not now_head:
            state = r.pr_state(pr) if r.pr_state is not None else None
            if state is None or state == "OPEN":
                return unread("the pull request could not be read open")
            return _write_filing(store, team, key, run, "merged" if state == "MERGED" else "refused", state, now)
        if now_head != head:
            return refused(f"the head is {now_head[:12]}, not {head[:12]}, the one the end read")
    try:
        got = r.gate(pr, head)
    except Exception as e:  # noqa: BLE001 — a gate that cannot run is no reading
        return unread(f"the gate could not run: {e}")
    verdict = (got or {}).get("verdict")
    if verdict == "fail":
        rows = ", ".join(str(x) for x in (got or {}).get("failed") or []) or "a row"
        return refused(f"the merge gate failed on {rows}")
    if verdict != "pass":
        return unread("the merge gate gave no reading")
    if r.begun is not None:  # just before the merge: a build may have begun an entry the run added findings to
        try:
            taken_up = r.begun(pr)
        except Exception as e:  # noqa: BLE001 — a ledger or a forge not read is no reading, whatever it raised
            return unread(f"whether its entries can still be added to could not be read: {e}")
        if taken_up:
            return refused(taken_up)
    try:
        why = r.land(pr, head)
    except Exception as e:  # noqa: BLE001 — a merge that cannot run is tried again
        why = f"the merge could not run: {e}"
    if why is None:
        return _write_filing(store, team, key, run, "merged", f"merged at {head[:12]}", now)
    from shiftlead.stage_merge import conflicts

    return refused(why) if conflicts(why) else unread(why)


def _write_filing(
    store: StageStore, team: str, key: str, run: Mapping[str, Any], outcome: str, reason: str, now: datetime
) -> dict | None:
    """The gate's end on the record, where it still names the filing the gate read; else None (the next pass reads it
    again)."""
    with store.locked():
        current = store.audit(team, key)
        if not current or stage_audit.filing_merging(current) != stage_audit.filing_merging(run):
            return None
        if current.get("filing_head") != run.get("filing_head"):
            return None
        out = stage_audit.filing_ended(current, outcome, reason, now)
        store.put_audit(team, key, out, again=True)
    if outcome != "merged":
        log.info("audit %s/%s: filing pull request #%s %s (%s)", team, key, run.get("filing"), outcome, reason)
    return out


def _size(
    run: Mapping[str, Any] | None,
    base: str | None,
    read_from: str | None,
    cfg: code_size.Config,
    r: AuditReach,
    now: datetime,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """What a session about to start is told of the code's size, and what its record then keeps (None: as it stands).
    `run` is the record of a run offered again, whose figures are told where they were read for the same `read_from`
    and base; else they are read now, and a read that fails holds nothing up."""
    kept = (run or {}).get("size")
    if isinstance(kept, Mapping) and kept.get("base") == base and kept.get("read_from") == read_from:
        return dict(kept), None
    if r.size is None:
        return None, None
    if not base:
        return {"unread": "the run has no base"}, None
    try:
        got = r.size(base, read_from, cfg)
    except Exception as e:  # noqa: BLE001 — figures not read are the session's to be told, never its start's failure
        log.warning("the code's size at %s could not be read: %s", base, e)
        return {"unread": str(e) or type(e).__name__}, None
    record = {**got, "base": base, "read_from": read_from, "day": now.date().isoformat()}
    return record, record


def _offer(  # noqa: C901 — TD-3724
    store: StageStore,
    team: str,
    key: str,
    run: Mapping[str, Any] | None,
    act: AuditAct,
    f: AuditFacts,
    r: AuditReach,
    was: Mapping[str, Any] | None,
    freed: bool = False,
    prior: Mapping[str, Any] | None = None,
    audit: Mapping[str, Any] | None = None,
    repo_run: Mapping[str, Any] | None = None,
) -> Made:
    """A start or an offer again: a session holds the run, with its claim, and the record says so. Called with the
    repo's lock let go (§4.9c act 5): once the session is created and claimed, the lock is taken again and the run is
    written only where its record still has the content `run` the act read (or is absent, as then) and the reach's
    second look finds nothing moved; else nothing is written and the session is named, with `moved`, for the caller
    to end. A session whose claim or record could not be written is named for the caller to end; the next pass offers
    afresh. `prior` is the audit's record a start read, whose `read_from` and `handed` the new run carries. A measured
    run's session (`start-session`, TD-3040) is offered as an offer again is, its base the measure's, and told its
    figures. Under `list:` a start carries the `ends` of `repo_run`, the repo's newest record under the key, and writes
    nothing where another became the newest meanwhile (TD-3645)."""
    fresh = run is None or act.name == "start"
    if fresh:
        base = r.head()
        if not base:
            return Made(False, "the default branch's head could not be read")
        read_from = _read_from(store, team, key, prior, base, r)
        started_at = stage_audit._stamp(f.now)  # the start `started` writes, which names the run's fix branch
    else:
        base = str(run.get("base") or "") or None
        read_from = stage_audit.read_from_of(run) or (_read_from(store, team, key, run, base, r) if base else None)
        started_at = str(run.get("started_at") or "") or None  # an offer again keeps the run's start, and its branch
    came = CAME.get(act.case) if act.name == "offer-again" else None
    measured = (run or {}).get("coverage") if not fresh else None
    told = sized = None
    if (cfg := code_size.config_of(audit)) is not None:
        told, sized = _size(run if act.name == "offer-again" else None, base, read_from, cfg, r, f.now)
    listed = None
    if audit is not None and flow3.list_of(audit) is not None:
        src = (repo_run if fresh else run) or {}
        last = src.get("started_at") if fresh else src.get("last_start")
        listed = {"ends": list(src.get("ends") or []), "last": last}
    try:
        holder = r.start(
            team,
            key,
            base,
            came,
            freed=freed,
            read_from=read_from,
            started_at=started_at,
            **({"measured": measured} if measured else {}),
            **({"size": told} if told else {}),
            **({"listed": listed} if listed is not None else {}),
        )
    except NoRoom as e:  # held for room: nothing written (§4.9 *Room on a host*, TD-2512)
        return Made(False, "held for room on its host", room=e.room)
    except NotStarted as e:  # the reason the note of a refusal that stands names (TD-2582)
        return Made(False, f"no session was started: {e}")
    except Exception as e:  # noqa: BLE001 — one audit's failure is that audit's
        return Made(False, f"the session could not be started: {e}")
    if holder is None:
        return Made(False, "no session was started")
    try:
        if refused := r.claim(holder, stage_audit.lease_ref(team, key)):
            return Made(False, f"the claim was refused: {refused}", end=holder)
        with store.locked():  # the second look (§4.9c act 5)
            moved = "its run record moved" if store.audit(team, key) != was else None
            if moved is None and fresh and listed is not None:
                now_newest = stage_audit.newest(_records(store, key).values())
                if (now_newest or {}).get("started_at") != (repo_run or {}).get("started_at"):
                    moved = "the repo's run of this audit moved"
            if moved or (r.look is not None and (moved := r.look(team))):
                return Made(False, f"{CREATE_MOVED}: {moved}", end=holder, moved=True)
            record = (
                stage_audit.started(holder, str(base), f.now, read_from=read_from, prior=prior)
                if fresh
                else stage_audit.again(run, holder, act, read_from=read_from)
            )
            if fresh and listed is not None:
                record = stage_audit.with_ends(record, listed["ends"], listed["last"])
            if sized is not None:  # else the record keeps the last figures read
                record["size"] = sized
            store.put_audit(team, key, record, again=not fresh)  # a run's start takes work (§4.4c)
    except StateMoved:  # no refusal: the started session is ended and the run chosen again (§4.9c)
        return Made(False, MOVED, end=holder, moved=True)
    except Exception as e:  # noqa: BLE001 — whatever failed, a started session must not be left unnamed
        return Made(False, f"the run did not start: {e}", end=holder)
    return Made(True)


def _queue(
    store: StageStore,
    team: str,
    key: str,
    run: Mapping[str, Any] | None,
    act: AuditAct,
    f: AuditFacts,
    reach: AuditReach,
    audit: Mapping[str, Any] | None,
) -> Made:
    """A start under `coverage:`, or a measure begun again (§4.9c *The home measures before the session starts*,
    TD-3040): the record written `measure: queued` at main's head with no holder, under the lock the caller holds, then
    the measure begun in a thread of its own. A measure begun again tells nobody and keeps the run's `read_from`."""
    if reach.measure is None or audit is None:
        return Made(False, "no measure can be begun on this host")
    base = reach.head()
    if not base:
        return Made(False, "the default branch's head could not be read")
    if act.name == "measure-again":
        read_from = stage_audit.read_from_of(run) or _read_from(store, team, key, run, base, reach)
    else:
        read_from = _read_from(store, team, key, run, base, reach)
    record = stage_audit.queued(base, f.now, f.agent_start, read_from=read_from, prior=run)
    store.put_audit(team, key, record, again=act.name == "measure-again")  # a measured start takes work
    try:
        reach.measure(team, key, audit, record)
    except Exception as e:  # noqa: BLE001 — a queued measure no thread took is begun again past its bound
        log.exception("the measure of audit %s/%s could not be begun", team, key)
        return Made(True, f"the measure could not be begun: {e}")
    return Made(True)


def _stale(team: str, key: str, run: Mapping[str, Any], reach: AuditReach, s: AuditReading) -> Made:
    """A running measure past its tools' timeouts and ten minutes from its slot's take ends as a tool that outlasts
    its timeout does: `other`, with the person's notice (TD-3040)."""
    if reach.other is None:
        return Made(False, "a run cannot be ended `other` on this host")
    mins = int((s.measure_bound + stage_audit.STALE_PAST.total_seconds()) // 60)
    try:
        reach.other(team, key, run, f"its measure outlasted its tools' timeouts, running {mins} minutes")
    except Exception as e:  # noqa: BLE001 — the next pass tries again
        return Made(False, f"the run could not be ended: {e}")
    return Made(True)


def _close_fix(team: str, key: str, run: Mapping[str, Any] | None, end: str, reach: AuditReach) -> None:
    """A run the home rests closes the pull request open from its fix branch, if one is, naming the run's end
    (§4.9c *A fix pull request its run does not hand on*, TD-3039). A close that fails is logged: the branch then
    stands with no record, and the next run, on a branch of its own, never names it."""
    branch = stage_audit.fix_branch(team, key, (run or {}).get("started_at"))
    if reach.close_fix is None or branch is None:
        return
    why = f"The audit {key} of team {team} ended this run unhanded ({end}): its next run reads the same range again."
    try:
        reach.close_fix(branch, why)
    except Exception:  # noqa: BLE001 — the rest is written all the same
        log.exception("the fix pull request of audit %s/%s could not be closed", team, key)


def make(  # noqa: C901 — TD-3724
    store: StageStore,
    team: str,
    key: str,
    every: stage_audit.Clock,
    act: AuditAct,
    s: AuditReading,
    f: AuditFacts,
    reach: AuditReach,
    *,
    was: str = "",
    audit: Mapping[str, Any] | None = None,
    listed: bool = False,
) -> Made:
    """Write `act` on the audit `key` of `team`, if a fresh read under the lock still chooses it and names the holder
    `was` that `s` read. The old holder, ended or live, is ended before anything starts, as `stage_make.make` ends a
    stage's (TD-2679): a live one holds the run's name, and an ended one would otherwise stay `exited` for good; one
    whose record is gone or `closed` is not ended again. A start's session is created with the lock let go (§4.9c
    act 5), the holder ended before it is let go."""
    with store.locked():
        run = store.audit(team, key)
        held = str(run.get("holder") or "") if run else ""
        view = run if listed else last_run(store, team, key, run, f)[0]
        if held != was or stage_audit.choose(view, every, s, f.now) != act:
            return Made(False, "the run record moved since it was read")
        base = None
        if act.name == "rest":  # read before a holder is ended, so a head not read ends nothing
            base = reach.head()
            if not base:
                return Made(False, "the default branch's head could not be read")
        freed = False
        was_s = _session(f, held)[1] if held else None
        if held and s.holder is not None and (not s.holder.ended or (was_s is not None and was_s.state != "closed")):
            try:  # the old holder, ended or live, is ended before another takes the run (§4.9c acts 4 and 5)
                live = reach.end(held)
                # a live holder's place is the replacement's (TD-2512); an ended one's was freed already
                freed = bool(live) and not s.holder.ended
            except Exception as e:  # noqa: BLE001 — nothing is started beside it; the next pass tries again
                return Made(False, f"the session holding the run could not be ended: {e}")
        if act.name == "rest":
            _close_fix(team, key, run, f"the run was {act.case or 'lost'} twice", reach)
            store.put_audit(team, key, stage_audit.rested(run or {}, act, str(base), f.now), again=True)
            return Made(True)
        if act.name == "drop":  # turned off or superseded: nothing takes the run, and its record holds nobody
            ended = stage_audit.dropped(run or {}, act, f.now)
            _close_fix(team, key, run, ended["ended"]["reason"], reach)
            store.put_audit(team, key, ended, again=True)
            return Made(True)
        if act.name in ("measure", "measure-again"):
            return _queue(store, team, key, view, act, f, reach, audit)
        if act.name == "measure-stale":
            return _stale(team, key, run or {}, reach, s)
        if act.name not in ("start", "offer-again", "start-session"):
            return Made(False, f"{act.name} is no audit's act")
        was = deepcopy(run)
    # the lock is let go while the session is created (§4.9c act 5)
    start = act.name == "start"
    prior = view if start else None
    return _offer(
        store,
        team,
        key,
        None if start else run,
        act,
        f,
        reach,
        was,
        freed,
        prior=prior,
        audit=audit,
        repo_run=s.repo_run,
    )


def step(  # noqa: C901 — TD-3724
    store: StageStore,
    team: str,
    audit: Mapping[str, Any],
    f: AuditFacts,
    reach: AuditReach,
    room: Room | None = None,
    *,
    counted: bool = True,
) -> AuditStep:
    """Take the audit's one act this pass, if it has one. With `room`, a start waits while the team has no room under
    its limit, and one made is taken from it; `counted` False: the team's room could not be counted, so none starts,
    and a step left with no act has no reading (§4.9 *What waits is said*, TD-2512)."""
    key = flow3.key_of(audit.get("name"))
    every = stage_audit.clock(audit.get("every"))
    try:
        run = store.audit(team, key)
    except (StateError, ValueError):
        log.exception("the run record of audit %s/%s could not be read", team, key)
        return AuditStep(team, key, read=False)
    try:
        if (landed := land_filing(store, team, key, run, reach, f.now)) is not None:
            run = landed
    except (StateError, ValueError):  # the mark stands as read; the next pass tries again
        log.exception("the filing pull request of audit %s/%s could not be written", team, key)
    try:
        if (back := give_back(store, team, key, run, reach)) is not None:
            run = back
    except (StateError, ValueError):  # the record stands as read; the next pass tries again
        log.exception("the handed pull requests of audit %s/%s could not be written", team, key)
    listed = flow3.list_of(audit) is not None
    view, waits = run, ""
    if not listed:
        try:
            view, waits = last_run(store, team, key, run, f)
        except (StateError, ValueError):
            log.exception("the repo's records of audit %s could not be read", key)
            return AuditStep(team, key, read=False)
    s = reading_on(team, key, view, every, f, reach, touching_of(audit.get("touching")), audit)
    if s is None or every is None:
        return AuditStep(team, key, read=s is not None)
    if not counted or room is not None:
        s = replace(s, within_size=counted and room is not None and room.audit_fits())
    begun = run is not None and (run.get("holder") or stage_audit.measuring(run) or run.get("measure") == "done")
    if waits or (key in f.left and not (begun and not (run or {}).get("ended"))):
        s = replace(s, may_start=False)  # another home's to start, or one under way there (§4.4c)
    if listed and not every.off:
        try:
            s = _listed(store, team, key, s, every, f, reach)
        except (StateError, ValueError):
            log.exception("the repo's records of audit %s could not be read", key)
            return AuditStep(team, key, read=False)
    act = stage_audit.choose(view, every, s, f.now)
    if act is not None and act.name == "nudge" and run is not None and s.holder is not None:
        h = s.holder
        got = nudge_holder(reach.nudge, str(run["holder"]), h.rest, h.idle_for, "audit", key, disk=h.spell_stopped)
        if got.get("skipped") != "build":  # writes nothing on the record, spends nothing (§4.9c act 4, TD-3459)
            return AuditStep(team, key, act=act, made=Made(True, str(got.get("answer") or "left")))
        s = replace(s, holder=cannot_nudge(h))  # no line reaches it: silent at two hours, as the act's write reads
        act = stage_audit.choose(view, every, s, f.now)
    if act is None:  # with no room counted, whether it would have started is unread: no wait it holds is settled
        return AuditStep(team, key, read=counted)
    try:
        made = make(
            store, team, key, every, act, s, f, reach, was=str((run or {}).get("holder") or ""), audit=audit,
            listed=listed,
        )  # fmt: skip
    except StateMoved:  # nothing was written: the act is chosen again at the next pass (§4.9c)
        log.info(
            "the audit act %s %s on %s/%s found the state branch moved; chosen again", act.name, act.case, team, key
        )
        return AuditStep(team, key, act=act)
    except Exception as e:  # noqa: BLE001 — one audit's failure must not stop the pass over the others
        log.exception("the audit act %s %s on %s/%s failed", act.name, act.case, team, key)
        return AuditStep(team, key, act=act, made=Made(False, f"the act failed: {e}"))
    if made.moved:  # a start's write moved: its started session is ended below, and the act chosen again
        log.info(
            "the audit act %s %s on %s/%s found the state branch moved; chosen again", act.name, act.case, team, key
        )
    if room is not None and act.name in ("start", "start-session") and (made.made or made.room is not None):
        room.take_audit()  # a start held for room keeps its place; an offer again's holder is counted already
    if not made.end:
        return AuditStep(team, key, act=act, made=made)
    try:
        reach.end(made.end)
    except Exception:  # noqa: BLE001 — the act is written; the session left running is reported, never raised
        log.exception("ending %s after the audit act on %s/%s failed", made.end, team, key)
        return AuditStep(team, key, act=act, made=made, unended=made.end)
    return AuditStep(team, key, act=act, made=made)


def audit_pass(
    store: StageStore, f: AuditFacts, reach: AuditReach, rooms: Mapping[str, Room] | None = None
) -> tuple[AuditStep, ...]:
    """One pass over the audits of each started team, by team and then in its flow's order. A team not started runs
    no audit, and its runs' records are left as they stand. A team in `f.limits` takes its room from `rooms`, the
    team's one `Room` carried from the pass's start, with every stage start of the pass taken from it, so its stages
    have gone first and a place a stage act frees during the pass reaches the next pass's audits, not this one's (§4.9
    *Room on a host*, TD-2512); a team with none there (its records could not be read for it) starts none of its
    audits, and those with no act have no reading."""
    steps = []
    for team in sorted(f.started):
        doc = f.docs.get(team) or {}
        room, counted = None, True
        if team in f.limits:
            room = (rooms or {}).get(team)
            counted = room is not None
        for audit in doc.get("audits") or []:
            if isinstance(audit, Mapping) and audit.get("name"):
                steps.append(step(store, team, audit, f, reach, room, counted=counted))
    return tuple(steps)
