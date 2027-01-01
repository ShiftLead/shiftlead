"""What the home reads of an entry's own text for a stage record (design §4.9c act 2, TD-2051).

`answer_on` reads the entry's Log, in file order and never by date: whether it carries the person's `decision` gate,
the label of the person's answer that last lifted it, and the mark of the question that answer lifted. Only a lift by
an answer counts: an override lifts the gate and answers nothing. A gate standing now means no answer is waiting, since
any lift in the Log was of an earlier gate.

`holder_on` reads what became of a record's holder from its session's record (§4.9c act 4). A holder the person or the
home stopped or holds is neither lost nor silent: one still there is `held`, and one whose end a Stop or a person made
is `stopped`. One whose end the machine made (`sessionorc.killed.machine_ended`: its tmux session gone, or a signal
not the person's own quit) is `killed`, which spends no offer once a stage; a record that is gone is not (TD-2819). A
claim released by `done` or `drop` is not a lapsed lease, so a live session that released its claim is judged by the
silent rule.

`ledger_on` reads where the entry stands in the ledger and its archive, and whether it is a design with parts.
`renumbered_on` reads the id an entry that left both was renumbered to, from the commit that removed its file.

`forge_on` reads what became of the record's pull request from the repo's rows, and whether the home's own pull request
archiving the entry is open. A pull request the rows do not hold is no reading, never a pull request that is gone.

`flow_on` reads whether a record's stage and flow still match its team's copy of the flow, `team_moved_on` whether the
entry's `Team:` line now names another team, and `carried_on` whether the work a moved entry carried is still live.

`nothing_to_read_on` reads whether an `only-when` stage has nothing to read (act 3). Passing it lets a pull request by
a review, so only a whole reading of its files at its current head that touches no protected file says so.

`pickable_on` reads whether an entry with no record may be offered (§4.9c *Ways in*), and `held_on` which open pull
requests a live session holds, the `held` that `stage_work.entry_work` is given.

`reading_on` puts them together into the one `Reading` of an entry, from what the tick's wiring has fetched, or None
where any part is no reading of it this pass. None of these writes anything.
"""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal, NamedTuple

from sessionorc import (
    adapters,
    board,
    entryid,
    gatesweep,
    held,
    ledger,
    ledgerboard,
    reports,
    scratch,
    work,
    workorders,
)
from sessionorc.agent_common import (
    OPEN_TOOL_CEILING,
    STAGE_NUDGES,
    own_question,
    shells_live,
    stage_rest,
    subagents_live,
)
from sessionorc.instants import instant
from sessionorc.killed import machine_ended
from sessionorc.mail import LEASE_TTL
from sessionorc.models import Session, is_ended, winding
from shiftlead import findings
from shiftlead.flow3 import key_of, sets_aside, way_in
from shiftlead.stage_acts import Holder, Reading
from shiftlead.stage_waits import wait_lines
from shiftlead.stage_work import EntryWork, RowIndex, entry_work

_ASKED = re.compile(r"asked by the stage record: (\S+)")
_ENTRY_FILE = entryid.FILE_RE


class EntryAnswer(NamedTuple):
    gate: bool
    lifted: str | None
    lifted_for: str | None
    mark: str | None = None  # the nonce of the Log's last `asked by the stage record:` note
    lifts: int = 0  # the Log's lifts of the gate, labelled or not
    go: bool = False  # the last of those lifts is a design's Go (`gatesweep.is_go`)


def answer_on(text: str, person: str) -> EntryAnswer:
    """`Reading.gate`, `.lifted`, `.lifted_for`, `.mark`, `.lifts` and `.go` from the entry's `text`, for the gate
    `decision (<person>)`. `mark`, `lifts` and `go` are read with the gate standing too, so a decision the home did not
    write can be adopted with the count of its lifts at that moment (§4.9c *A decision already standing is adopted,
    never asked over*, TD-3029). Raises `ledgerboard.Refused` on a text that is not one readable entry: the caller has
    no reading of that entry this pass and acts on nothing, because reading it as *no gate, no answer* would ask the
    person a question again."""
    gate = f"decision ({person})"
    key = ledgerboard._gate_key(gate)
    asked = lifted = lifted_for = None
    lifts, last = 0, None
    for line in ledgerboard.log_lines(text):
        if line.get("kind") == "gate-lifted" and ledgerboard._gate_key(str(line.get("gate"))) == key:
            lifts, last = lifts + 1, line
            lifted, lifted_for = (line["label"], asked) if line.get("label") is not None else (None, None)
        elif line.get("kind") == "note" and (mark := _ASKED.fullmatch(str(line.get("text")))):
            asked, lifted, lifted_for = mark.group(1), None, None
    go = gatesweep.is_go(last)
    if ledgerboard._carried(text, gate) is not None:
        return EntryAnswer(True, None, None, asked, lifts, go)
    return EntryAnswer(False, lifted, lifted_for, asked, lifts, go)


class EntryLedger(NamedTuple):
    entry: Literal["open", "archived"]
    design: bool = False
    open_parts: int = 0
    had_parts: bool = False
    live_check: bool = False
    moved: bool = False  # the ledger declares `Ledgerboard: 4` (§4.4b)


def _parent(e: dict) -> int | None:
    par = ledgerboard.parse_part_of(e.get("part_of_raw"))[0]
    return ledgerboard._num(par) if par else None


class LedgerIndex(NamedTuple):
    """What `ledger_on` reads of a ledger's and its archive's text, once for every entry asked of them."""

    live: Mapping[int, tuple[str, int | None]]  # an open entry's number to its kind's first word and its parent
    parts: Mapping[int, int]  # an entry's number to its open parts
    gone: frozenset[int]  # the archived entries' numbers
    had: frozenset[int]  # the numbers an archived entry was a part of
    moved: bool = False


def index_ledger(text: str, archive: str | None) -> LedgerIndex:
    """The index of a ledger's text and its archive's. Parsing them takes a third of a second on a ledger of 2,000
    entries, so a pass makes it once (TD-2576)."""
    live: dict[int, tuple[str, int | None]] = {}
    parts: Counter[int] = Counter()
    for e in ledgerboard.entries(text):
        parent = _parent(e)
        live.setdefault(ledgerboard._num(e["id"]), (ledgerboard.first_word(e["fields"].get("kind")), parent))
        if parent is not None:
            parts[parent] += 1
    gone = ledgerboard.entries(archive or "")
    had = (_parent(e) for e in gone)
    return LedgerIndex(
        live,
        parts,
        frozenset(ledgerboard._num(e["id"]) for e in gone),
        frozenset(p for p in had if p is not None),
        ledger.is_moved(text),
    )


def ledger_on(tid: str, text: str, archive: str | None, index: LedgerIndex | None = None) -> EntryLedger | None:
    """`Reading.entry`, `.design`, `.open_parts` and `.had_parts` of `tid`, from the ledger's and the archive's text,
    an id matched by its number. None: the entry is in neither, so the caller looks for a renumbering, and with none
    has no reading of it this pass. `index` is those texts' own, for a caller that asks of many entries."""
    n = ledgerboard._num(tid)
    at = index_ledger(text, archive) if index is None else index
    own = at.live.get(n)
    if own is None:
        return EntryLedger("archived") if n in at.gone else None
    kind, parent = own
    open_parts = at.parts.get(n, 0) - (parent == n)  # never a part of itself
    return EntryLedger(
        "open",
        design=kind == "design-first",
        open_parts=open_parts,
        live_check=kind == "live-check",
        had_parts=bool(open_parts) or n in at.had,
        moved=at.moved,
    )


def renumbered_on(root: Path | str, ref: str, rel: str, tid: str) -> str | None:
    """The id `tid` was renumbered to: the entry file the commit that last removed `<rel>/<tid>.md` on `ref` renamed it
    to, in the same directory. None where git cannot say, or where that commit deleted the file outright."""
    old = f"{rel.rstrip('/')}/{tid}.md"
    commit = (ledger._git(root, "log", "-1", "--format=%H", "--diff-filter=D", ref, "--", old) or "").strip()
    if not commit:
        return None
    out = ledger._git(root, "diff-tree", "-r", "-M", "--name-status", "-z", f"{commit}^", commit)
    fields = (out or "").split("\0")
    for at, field in enumerate(fields[:-2]):
        if field.startswith("R") and fields[at + 1] == old:
            new = PurePosixPath(fields[at + 2])
            found = _ENTRY_FILE.fullmatch(new.name)
            return found.group(1) if found and new.parent == PurePosixPath(old).parent else None
    return None


class EntryForge(NamedTuple):
    pr_state: Literal["open", "merged", "closed"] | None = None
    head: str | None = None
    archive_open: bool = False


def forge_on(tid: str, pr: int | None, rows: Iterable[Mapping[str, Any]] | RowIndex) -> EntryForge | None:
    """`Reading.pr_state`, `.head` and `.archive_open` of `tid`, whose record carries pull request `pr`, from the repo's
    rows or their index. None: the rows do not hold `pr`, or hold it in a state this cannot read, so the caller has no
    reading of the entry this pass and acts on nothing. Only an open pull request has a head a move can carry."""
    index = RowIndex.of(rows)
    archive_open = index.titled(board.archive_subject(tid))
    if pr is None:
        return EntryForge(archive_open=archive_open)
    row = index.row(pr)
    state = row.get("state") if row else None
    if state not in ("open", "merged", "closed"):
        return None
    return EntryForge(state, (row.get("head") or None) if state == "open" else None, archive_open)


def rows_for(
    reads: Iterable[Iterable[Mapping[str, Any]]],
    wanted: Iterable[int],
    read_one: Callable[[int], Mapping[str, Any] | None],
) -> tuple[Mapping[str, Any], ...]:
    """The repo's rows for `forge_on`, one per number. `reads` go latest first, so a stale open row never hides a merge.
    Each of `wanted`, the records' pull requests, that no read holds is read by its number; one that cannot be read
    stays missing, which is no reading of its entry this pass."""
    rows: list[Mapping[str, Any]] = []
    seen: set[Any] = set()
    for read in reads:
        for row in read:
            number = row.get("number")
            if number not in seen:
                seen.add(number)
                rows.append(row)
    for number in sorted(set(wanted) - seen):
        if (row := read_one(number)) is not None:
            rows.append(row)
    return tuple(rows)


class EntryFlow(NamedTuple):
    stage_known: bool
    flow_current: bool


def _kind_of(doc: Mapping[str, Any] | None, key: str) -> str | None:
    """What the stage `key` of `doc` does, or None where `doc` has no such stage."""
    for st in (doc or {}).get("stages") or []:
        if isinstance(st, Mapping) and key_of(st.get("name")) == key:
            return str(st.get("does"))
    return None


def flow_on(record: Mapping[str, Any], doc: Mapping[str, Any], was: Mapping[str, Any] | None = None) -> EntryFlow:
    """`Reading.stage_known` and `.flow_current` of `record` against `doc`, its team's copy of the flow. A record stores
    no stage's kind, so a key both flows have under different kinds is seen only through `was`, the flow the record was
    written under, where the caller still holds it; without it a key the copy has reads as known."""
    key = str(record.get("stage"))
    kind = _kind_of(doc, key)
    before = _kind_of(was, key)
    return EntryFlow(kind is not None and (before is None or before == kind), record.get("flow") == doc.get("name"))


def team_moved_on(team: str | None, named: str | None, teams: Collection[str]) -> bool:
    """`Reading.team_moved`: the entry's `Team:` line, `named`, names another of the repo's `teams` than the record's
    `team`. No line, or a name no team of the repo holds, moves nothing: closing a record for a team that cannot take
    the entry would strand it."""
    if not team or not named:
        return False
    word = named.casefold()
    return word != team.casefold() and any(word == t.casefold() for t in teams)


def carried_on(
    record: Mapping[str, Any], text: str, rows: Iterable[Mapping[str, Any]], branches: Collection[str]
) -> bool:
    """`Reading.carried_open` of a closed `record`: what it carried is still an open pull request, or a branch still
    pushed where the rows do not hold that pull request, and the entry's `text` logs no archive or reopen on or after
    the day the record closed. A Log's dates are days, so one of the same day counts as since the move."""
    carried = record.get("carried") or {}
    closed = str(record.get("closed_at") or "")[:10]
    if not carried or not closed:
        return False
    try:
        lines = ledgerboard.log_lines(text)
    except ledgerboard.Refused:
        return False
    if any(ln.get("kind") in ("archived", "reopened") and str(ln.get("date")) >= closed for ln in lines):
        return False
    row = next((r for r in rows if carried.get("pr") and r.get("number") == carried["pr"]), None)
    if row is not None:
        return row.get("state") == "open"
    return bool(carried.get("branch")) and carried["branch"] in branches


def only_when_protected(record: Mapping[str, Any], doc: Mapping[str, Any]) -> bool:
    """Whether the record's stage in `doc` runs `only-when: protected-files`."""
    key = str(record.get("stage"))
    stage = next(
        (s for s in doc.get("stages") or [] if isinstance(s, Mapping) and key_of(s.get("name")) == key),
        None,
    )
    return stage is not None and stage.get("only-when") == "protected-files"


def nothing_to_read_on(
    record: Mapping[str, Any],
    doc: Mapping[str, Any],
    head: str | None,
    read_at: str | None,
    files: Collection[str] | None,
    protected: Collection[str] | None,
) -> bool:
    """`Reading.nothing_to_read`: the record's stage in `doc` is `only-when: protected-files`, and `files`, the pull
    request's changed files as read at commit `read_at`, touch none of `protected`, the repo's `held:` globs. `head` is
    the pull request's head now, so a push since the read is no reading. `files` None or empty, or `protected` None,
    is no reading either and the stage keeps its review; `protected` empty is a repo read to have no protected files."""
    if not only_when_protected(record, doc):
        return False
    if not head or read_at != head or not files or protected is None:
        return False
    return not held.match(files, protected)


def pickable_on(entry: dict[str, Any], team: str) -> bool:
    """`Reading.pickable` of an entry from the repo's reading, for `team`: one nothing keeps a session from
    (`ledger.classify`, §4.4 *Whether a session can take an entry is one answer*, TD-3417), of this team where it
    names one (`ledger.team_allows`). The `taken` mark is the count's alone and keeps nothing from an offer: the pass
    finds the records and pull requests for itself. A live check whose gates have lifted is taken by the stage for
    `other`; a work order is no entry."""
    if entry.get("work_order"):
        return False
    return ledger.classify(entry)["held"] in ("", "taken") and ledger.team_allows(entry, team)


def held_on(prs: Iterable[dict[str, Any]], records: Iterable[Any]) -> frozenset[int]:
    """The numbers of the open pull requests in `prs` that a live session holds, by the test the red-PR orders use.
    `records` are the sessions of the pull requests' own repo: a number or a branch name means nothing across repos."""
    live = list(records)
    return frozenset(
        pr["number"]
        for pr in prs
        if isinstance(pr.get("number"), int)
        and pr.get("state") == "open"
        and any(workorders.holds_pr(r, pr) for r in live)
    )


def _lapsed(s: Session, tid: str, now: datetime, spell_end: datetime | None = None) -> bool:
    """Whether the session's claim on `tid` ran out unrenewed. A derived claim holds no clock, as `_lease` reads it.
    Its own open question about `tid` holds the lease, and that question's close counts as one more claim instant
    (design §4.9c *Lost*, TD-2898), as a full disk's end does (`spell_end`, TD-3461)."""
    claims = [p for p in s.progress if p.ref == tid and p.status == "claimed"]
    if not claims or any(p.source != "declared" for p in claims):
        return False
    is_open, closed = own_question(s, tid)
    if is_open:
        return False
    instants = [at for p in claims if (at := instant(p.at)) is not None]
    instants += [at for at in (closed, spell_end) if at]
    return not any(now - at < LEASE_TTL for at in instants)


def _silent_from(s: Session, tid: str) -> datetime | None:
    """How long since the session last took a turn or did work, or its own question about `tid` closed (design §4.9c
    *Lost*: the close counts as a turn for silent, TD-2898); never negative, since a node's clock may run ahead. The
    clock of Silent for a holder not reading `idle`, live or ended: its state's start moves at every flip between
    `working` and `stalled?`, and at an exit, so it is no instant of this one (§4.9c act 4, TD-3459)."""
    seen = [at for v in (s.work_at, s.turn_at, s.created) if (at := instant(v)) is not None]
    if (closed := own_question(s, tid)[1]) is not None:
        seen.append(closed)
    return max(seen) if seen else None


def _since(at: datetime | None, now: datetime) -> timedelta:
    return max(now - at, timedelta(0)) if at is not None else timedelta(0)


def _composer_read(adapter: str) -> bool:
    """Whether a line could go into a record of `adapter`'s composer (§4.9c act 4, TD-3459): it runs an agent and its
    adapter reads a composer. An adapter this host does not know, a node's alone, is left to that node to answer."""
    if not adapters.has_agent(adapter):
        return False
    found = adapters.find(adapter)
    return found is None or getattr(found, "composer", None) is not None


def _nudge_on(s: Session, tid: str, now: datetime) -> dict[str, Any]:
    """`Holder`'s nudge fields for the live session `s` holding `tid` (§4.9c act 4 *Nudged before it is replaced*,
    TD-3459): for one reading `idle`, its rest, read as `agent_common.stage_rest` reads it with the close of its own
    question about `tid`, and `idle_for` from it; what its record's `stage_nudge` says of this rest; and whether a line
    can go in."""
    mark = s.stage_nudge if isinstance(s.stage_nudge, dict) else {}
    can = s.told and _composer_read(s.adapter) and int(mark.get("sent") or 0) < STAGE_NUDGES
    if s.state != "idle" or (rest := stage_rest(s, own_question(s, tid)[1])) is None:
        return {"told": s.told, "nudgeable": can}
    this = instant(mark.get("rest")) == rest
    tried = instant(mark.get("tried_at")) if this else None
    return {
        "told": s.told,
        "nudgeable": can,
        "rest": rest,
        "idle_for": max(now - rest, timedelta(0)),
        "tried_for": max(now - tried, timedelta(0)) if tried is not None else None,
        "nudged": this and bool(mark.get("sent_at")),
    }


def _spell_end(spells: list[dict[str, Any]], now: datetime) -> datetime | None:
    """The latest end among a host's full spells, one more instant for a live holder there (§4.9c act 4, TD-3461)."""
    ends = [at for one in spells if (at := instant(one.get("until"))) is not None and at <= now]
    return max(ends) if ends else None


def holder_on(
    s: Session | None,
    tid: str,
    now: datetime,
    *,
    open_ask: bool = False,
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None,
) -> Holder:
    """`Reading.holder` for the session `s` holding `tid` (None: its record is gone). `open_ask`: it has an open ask of
    its own, which the caller reads from the mail. `disk_full`: the hosts' full temporary disk spells by host, as the
    home keeps them (§4.6, TD-3460); the holder's host's alone count (§4.9c act 4, TD-3461)."""
    if s is None:
        return Holder(ended=True)
    ended = is_ended(s)
    live_hold = bool(s.gated or s.stop_held or winding(s)) or s.state in ("limited", "unreachable")
    open_prompts = s.pendings or ([s.pending] if s.pending else [])
    permission = any(p.kind == "permission" for p in open_prompts)
    tool_at = instant(s.tool_open_at)  # a lost tool-end must not hold it from silent for good, as the tick reads it
    stopped = ended and work._how_stopped(s) is not None
    busy = (tool_at is not None and now - tool_at <= OPEN_TOOL_CEILING) or subagents_live(s, now) or shells_live(s, now)
    nudge = {} if ended else _nudge_on(s, tid, now)  # the rest, for one reading `idle` (§4.9c act 4, TD-3459)
    spells = list((disk_full or {}).get(s.host) or ())
    full = not ended and scratch.open_spell(spells) is not None
    spell_end = None if ended else _spell_end(spells, now)
    # Silent's clock, the spell's end left out: the rest of one reading `idle`, the four instants of any other
    clock = nudge.get("rest") or _silent_from(s, tid)
    in_spell = clock is not None and scratch.full_spell_at(spells, clock) is not None
    idle_for = nudge.pop("idle_for") if "idle_for" in nudge else _since(_silent_from(s, tid), now)
    created = instant(s.created)
    return Holder(
        ended=ended,
        lease_lapsed=False if full else _lapsed(s, tid, now, spell_end),
        held=bool(s.suspended or s.moving) or (not ended and live_hold),  # a move's mark: neither lost nor silent
        stopped=stopped,
        person=not ended and not s.unattended,
        idle_for=idle_for,
        silent_for=min(idle_for, _since(spell_end, now)) if spell_end else None,
        full=full,
        spell_stopped=not ended and not full and "rest" in nudge and in_spell,
        full_disk=in_spell,
        waiting=open_ask or busy or any(p.kind != "permission" for p in open_prompts),
        permission=permission,
        never_took=_never_took(s),
        at_composer=s.state == "idle",
        age=_since(max(created, spell_end) if created and spell_end else created, now),
        killed=ended and not stopped and machine_ended(s.ended),  # §4.9c act 4 *A kill counts no offer* (TD-2819)
        **nudge,
    )


def _never_took(s: Session) -> bool:
    """Whether the session has taken no turn since it was created (§4.9c act 4, TD-2642): a record a hook has reached
    (`hook_seen_at`) with no hook naming work (`work_at`) after its brief was typed (`first_prompt_sent_at`), or whose
    brief was never typed. Both stamps are the host agent's own clock. One no hook reaches cannot be read so."""
    if not s.hook_seen_at:
        return False
    sent = instant(s.first_prompt_sent_at)
    if sent is None:
        return True
    work = instant(s.work_at)
    return work is None or work <= sent


@dataclass(frozen=True)
class EntryFacts:
    """What the tick's wiring fetched for one entry.

    `ledger` is `ledger_on`'s answer and `renumbered_to` `renumbered_on`'s. `text` is the entry's own file, `entry` its
    row in the repo's reading, `named` its `Team:` line and `teams` the repo's teams. `doc` is the team's copy of the
    flow and `was` the flow the record was written under. `rows` are the repo's pull requests and `index` theirs, made
    once by a caller that asks of many entries, `held` is `held_on`'s
    answer and `session` the holder's record. `may_start` is whether the team may start a session, `within_size`
    whether the offer's stage and the team have room, and `holds_new` whether the team is over a Balance line, so only
    an entry already in a stage is offered (§4.9d *Holds new work*). `flow_text` is `doc`'s own text, as the team's turn
    chose it, which an offer hashes and never reads again (§4.9c *The flow's content hash*). `gates` False: the repo
    reads unserved, so a `merging` record's gate is not run and the record stays `merging` (§4.9d *A team whose repo is
    unserved is not started*, TD-2936).
    """

    tid: str
    person: str
    team: str
    now: datetime
    doc: Mapping[str, Any]
    repo: str = ""  # the repo's name: whose prefixes a pull request's branch is read by
    ledger: EntryLedger | None = None
    renumbered_to: str | None = None
    text: str | None = None
    entry: dict[str, Any] | None = None
    named: str | None = None
    teams: Collection[str] = ()
    rows: tuple[Mapping[str, Any], ...] = ()
    index: RowIndex | None = dataclasses.field(default=None, compare=False)
    held: Collection[int] = ()
    jobs: Collection[int] = ()
    branches: Collection[str] = ()
    was: Mapping[str, Any] | None = None
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None
    # for a record marked `set_aside_from`: a live build session of the entry remains, or a node that may hold one
    # is unread (§4.9c *The build's session has gone first*)
    build_live: bool = False
    # the numbers of the pull requests of given rows a live session holds, None where a node with a checkout is unread
    holds: Callable[[Iterable[Mapping[str, Any]]], Collection[int] | None] | None = None
    session: Session | None = None
    open_ask: bool = False
    read_at: str | None = None
    files: Collection[str] | None = None
    protected: Collection[str] | None = None
    merge_running: bool = False
    may_start: bool = False
    within_size: bool = False
    holds_new: bool = False
    flow_text: str | None = None
    gates: bool = True
    claimed_elsewhere: bool = False  # a live session of another home claims it, so it is offered to nobody (§4.4c)


def reading_on(record: Mapping[str, Any] | None, f: EntryFacts) -> Reading | None:
    """The `Reading` of `f.tid` for `stage_acts.choose`. None: the entry is in neither file and was not renumbered, its
    text is missing or unreadable, or the rows do not hold the record's pull request, so the caller acts on nothing this
    pass. A closed record is read as no record is: what it once named is not asked of the forge."""
    if f.renumbered_to:
        return Reading(renumbered_to=f.renumbered_to, merge_running=f.merge_running)
    if f.ledger is None:
        return None
    if f.ledger.entry == "archived":
        return Reading(entry="archived", merge_running=f.merge_running)
    if f.text is None:
        return None
    try:
        answer = answer_on(f.text, f.person)
    except ledgerboard.Refused:
        return None
    live = record if record is not None and not record.get("closed_at") else None
    prs = f.rows if f.index is None else f.index
    forge = forge_on(f.tid, live.get("pr") if live else None, prs)
    if forge is None:
        return None
    common = {
        "design": f.ledger.design,
        "live_check": f.ledger.live_check,
        "group": findings.group_kind(f.text),
        "open_parts": f.ledger.open_parts,
        "had_parts": f.ledger.had_parts,
        "wait_lines": wait_lines(f.text),
        "archive_open": forge.archive_open,
        "merge_running": f.merge_running,
        "gate": answer.gate,
        "lifted": answer.lifted,
        "lifted_for": answer.lifted_for,
        "mark": answer.mark,
        "lifts": answer.lifts,
        "go": answer.go,
        "may_start": f.may_start,
        "sent_backs": sum(1 for x in ledgerboard.log_lines(f.text) if x["kind"] == "sent-back"),
        "within_size": f.within_size,
        "holds_new": f.holds_new,
        "behind": tuple(workorders.blocked_behind(f.entry)) if f.entry is not None else (),
    }
    over = set((live or {}).get("answer_over") or ())
    common["entry_waits"] = f.entry is not None and (
        workorders.gate_wait(f.entry, f.person, f.now.date()) is not None or bool(set(common["behind"]) - over)
    )
    if live is None:
        # what the record **Back to design…** closed set aside is no work of the entry's (§4.4b)
        handed = record if record is not None and record.get("sent_back_closed") else {}
        passed = {x.get("pr") for x in handed.get("set_aside") or [] if isinstance(x, Mapping)}
        return Reading(
            pickable=f.entry is not None and not f.claimed_elsewhere and pickable_on(f.entry, f.team),
            work=entry_work(f.tid, prs, held=f.held, jobs=f.jobs, passed=passed, repo=f.repo),
            carried_open=record is not None and carried_on(record, f.text, f.rows, f.branches),
            **common,
        )
    flow = flow_on(live, f.doc, f.was)
    aside = {x.get("pr") for x in live.get("set_aside") or [] if isinstance(x, Mapping)}
    to = way_in(f.doc, True)
    # the press rewrote the entry's `Kind:`, so the record's own word is read; one that keeps none leaves a stage
    # its flow lacks as a design, which closes nothing
    was_design = bool(live.get("design_first", True))
    back_aside = f.ledger.moved and (
        bool(live.get("set_aside_from"))
        or (to is not None and sets_aside(live, f.doc, to, design=was_design, live_check=bool(live.get("live_check"))))
    )
    carried = next((r for r in f.rows if live.get("pr") and r.get("number") == live["pr"]), None)
    current = next((x for x in f.doc.get("stages") or [] if key_of(x.get("name")) == live.get("stage")), None)
    return Reading(
        at_review=current is not None and current.get("does") == "review",
        pr_theirs=carried is not None and carried.get("state") == "open" and reports.another_login(carried),
        back_aside=back_aside,
        build_live=f.build_live,
        pr_state=forge.pr_state,
        head=forge.head,
        team_moved=team_moved_on(live.get("team"), f.named, f.teams),
        stage_known=flow.stage_known,
        flow_current=flow.flow_current,
        nothing_to_read=nothing_to_read_on(live, f.doc, forge.head, f.read_at, f.files, f.protected),
        holder=holder_on(f.session, f.tid, f.now, open_ask=f.open_ask, disk_full=f.disk_full)
        if live.get("holder")
        else None,
        # a record naming no pull request reads the forge's find, which reconcile writes on it (TD-2643)
        work=EntryWork("none")
        if live.get("pr")
        # one set aside, or left as another's, is never the entry's
        else entry_work(f.tid, prs, held=f.held, jobs=f.jobs, passed=aside, repo=f.repo),
        **common,
    )
