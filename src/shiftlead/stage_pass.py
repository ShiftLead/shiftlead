"""One entry's turn in the tick's pass over the stage records (design §4.9c *The home acts only where no session will*,
TD-2051).

`step` reads the entry, chooses its one act and makes it, by the module that makes that act, then ends the session the
act took the record from. What it is given to reach the world (`gate`, `land`, `start`, `claim`, `end`) is the tick's
wiring, so one entry's failure is that entry's: it is returned as a `Step` and the pass goes on to the next.
`team_pass` is one team's whole pass: it ends the sessions a crash stranded, stores the team's flow copy once the
records are read, and takes a step on each open record and each entry the team's lane may take. `repo_facts` makes a
team's `RepoFacts` from the pass's reads, and `repo_pass` is one repo's pass over its teams, keeping between passes what
the next one needs. Nothing calls this yet.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import ledgerboard, naming
from shiftlead import flow3, stage_make, stage_merge, stage_size, stage_start
from shiftlead import org as orgmod
from shiftlead.stage_acts import NUDGE, Act, Reading, cannot_nudge, choose
from shiftlead.stage_end import ForgeFacts
from shiftlead.stage_fetch import (
    TD_ID,
    LedgerRead,
    RepoFacts,
    SessionsRead,
    TeamFlow,
    facts_on,
    held_read,
    lost_ids,
    over_line,
    rows_of,
    stranded,
    team_flow,
    teams_on,
)
from shiftlead.stage_make import Made
from shiftlead.stage_read import EntryFacts, LedgerIndex, pickable_on, reading_on
from shiftlead.stage_start import Work
from shiftlead.stagerecord import ANY, StageStore, StateError, StateMoved, flow_version, session_fields
from shiftlead.statebranch import NOWHERE, Elsewhere

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Reach:
    """How an act reaches the world: the merge gate and the merge, a session's start and claim, and a session's end."""

    gate: stage_merge.Gate
    land: stage_merge.Land
    start: Callable[[str, Work], str | None]
    claim: Callable[[str, str], str | None]
    end: Callable[[str], None]
    spent: Callable[[str], Any] | None = None  # a session id's `models` sums, for the offer's `spent_before` (§4.9c)
    briefs: Callable[[Mapping[str, Any]], list[dict[str, str]]] | None = None  # each stage's resolved brief, to hash
    finish: Callable[[str, str], Any] | None = None  # closes a finished session rested at a stamp; None: closes none
    # an offer's second look (§4.9c act 5): what moved of the flow pick, the flow as read now, the team's started mark
    # and the entry `tid` in the ledger since the pass read them, or None; None reads nothing
    look: Callable[[str], str | None] | None = None
    head: stage_merge.Head | None = None  # a merge's pull request read again by its number (TD-2772); None reads none
    # closes an ended session no open record names, with its why (§4.9c act 5, TD-2679); None: closes none
    close_ended: Callable[[str, str], Any] | None = None
    # types the line to a holder at rest, through its host (§4.9c act 4, TD-3459): `stage_start.nudge`; None: none
    nudge: stage_start.Nudge | None = None
    # the forge as the act that sets a build's work aside reads and closes it (§4.9c); None reads it with no login, so
    # every pull request's owner is unread and nothing of another's is closed
    forge: ForgeFacts | None = None
    # closes a new session whose claim was refused, its record saying why (§4.9c act 5, TD-4130); None closes it by
    # `end`
    end_refused: Callable[[str, str], Any] | None = None
    # the home's memory of the offers whose claim was refused, `{<id>: (when, why)}`, which `step` reads and writes;
    # None remembers none
    refusals: dict[str, tuple[datetime, str]] | None = None


def reach_for(
    call: Callable[..., Any],
    org: orgmod.Org,
    team: orgmod.TeamDef,
    doc: dict[str, Any],
    gate: stage_merge.Gate,
    land: stage_merge.Land,
    head: stage_merge.Head | None = None,
    room_out: dict[str, dict[str, Any]] | None = None,
    forge: ForgeFacts | None = None,
    pressed_on: Mapping[str, str] | None = None,
    **where: Any,
) -> Reach:
    """A `Reach` through the host agent's `call`. `where` is `stage_start.launch`'s placing of the session (`host`,
    `here`, `place`, `flow_dir`, `files`); `head` reads a merge's pull request again by its number (TD-2772). The
    team's started mark is read at each start. `room_out` is the repo pass's hosts that refused a start for room
    (§4.9 *Room on a host*, TD-2512), shared by every start of the pass. `pressed_on` names, by entry, the home whose
    log holds the press a live check waited on where this one's does not, which its session is told (§4.4c)."""

    def start(key: str, work: Work) -> str | None:
        if name := (pressed_on or {}).get(work.entry):
            work = dataclasses.replace(work, pressed_on=name)
        got = stage_start.launch(org, team, doc, key, work, **where)
        made = stage_start.start(call, org, team, got, room_out=room_out)
        return stage_start.holder_of(got, made) if made else None

    return Reach(
        gate=gate,
        land=land,
        head=head,
        start=start,
        claim=lambda holder, tid: stage_start.claim(call, holder, tid),
        end=lambda holder: stage_start.end(call, holder),
        end_refused=lambda holder, why: stage_start.end(call, holder, why),
        finish=lambda holder, stamp: stage_start.finish(call, holder, stamp),
        close_ended=lambda holder, why: stage_start.close_ended(call, holder, why),
        nudge=lambda holder, rest, line: stage_start.nudge(call, holder, rest, line),
        spent=lambda sid: call("seats", record=sid)["models"],
        briefs=lambda flow: stage_start.briefs(org, team, flow, **where),
        forge=forge,
    )


@dataclass(frozen=True)
class Step:
    """What one entry's turn did. `read` False: no reading of it this pass. `act` None: nothing to do. `unended`: a
    session the act took the record from and that could not be ended, which no record names any more. `moved`: the
    act's write found the branch moved under it (`StateMoved`), so nothing was written and the act is chosen again at
    the next pass; it counts toward no standing refusal (§4.9c *A write is made only over the tip its act read*).
    `resting`: the record's refused landing waits out its hour, which neither counts toward nor ends a standing
    refusal (§4.9c *A refused landing is said once*, TD-3029)."""

    tid: str
    read: bool = True
    act: Act | None = None
    made: Made | None = None
    unended: str | None = None
    moved: bool = False
    resting: bool = False


CLAIM_RETRY = timedelta(hours=1)  # an offer whose claim was refused is made again no sooner than this (TD-4130)
LANDING_RETRY = timedelta(hours=1)  # a refused landing is tried again no sooner than this after its last try
LAND = Act("reconcile", "land-intent")


def _rests(record: Mapping[str, Any] | None, tid: str, now: datetime, tries: Mapping[str, datetime] | None) -> bool:
    """Whether `record`'s intent carries a refused landing last tried under `LANDING_RETRY` ago, by `tries`, the
    home's memory of each record's last try: a restart, which remembers none, tries once at its first pass."""
    intent = (record or {}).get("intent") or {}
    last = (tries or {}).get(tid)
    return bool(intent.get("refused")) and last is not None and now - last < LANDING_RETRY


def _make(
    store: StageStore, act: Act, s: Reading, f: EntryFacts, reach: Reach, copy: str | None | object = ANY
) -> Made:
    doc = dict(f.doc)
    if act.name == "reconcile" and act.case in stage_make.SET_ASIDE:
        forge = reach.forge or ForgeFacts(store.root)
        holds = f.holds or (lambda _rows: None)
        return stage_make.set_aside(store, f.tid, act, s, doc, forge, holds=holds, jobs=f.jobs)
    if act == stage_merge.MERGING:
        return stage_merge.run(store, f.tid, act, s, doc, f.person, reach.gate, reach.land, f.now, reach.head)
    if act.name == "offer":
        version = _version(f, doc, reach)
        look = reach.look
        return stage_make.offer(
            store,
            f.tid,
            act,
            s,
            doc,
            reach.start,
            reach.claim,
            team=f.team,
            spent=reach.spent,
            version=version,
            copy=copy,
            look=(lambda: look(f.tid)) if look is not None else None,
        )
    session = session_fields(f.session) if f.session is not None else None
    return stage_make.make(store, f.tid, act, s, doc, f.person, session=session, spent=reach.spent)


def _version(f: EntryFacts, doc: Mapping[str, Any], reach: Reach) -> tuple[str, str] | None:
    """The flow's canonical text and hash for an offer (§4.9c *The flow's content hash*): the text the team's turn chose
    and each stage's brief as a start reads it now. None, the offer made as without it, where the reach reads no
    briefs, the pass has no text, or a brief cannot be read (logged)."""
    if reach.briefs is None or f.flow_text is None:
        return None
    try:
        return flow_version(f.flow_text, reach.briefs(doc))
    except Exception:  # noqa: BLE001 — the checkout's, a brief's, a decode's or an encode's error: offered unhashed
        log.warning("%s: the flow's briefs could not be read for its hash; flow_hash is null", f.tid, exc_info=True)
        return None


def offer_stage(record: Mapping[str, Any] | None, s: Reading, doc: Mapping[str, Any]) -> str | None:
    """The stage an offer of the entry would start a session in: an open record's own, else the way in for its kind."""
    if record is not None and not record.get("closed_at"):
        return str(record["stage"]) if record.get("stage") else None
    return way_in(doc, s.design)


def way_in(doc: Mapping[str, Any] | None, design: bool) -> str | None:
    """The stage a new entry starts in, by its kind (§4.9c *Ways in*); None with no flow read."""
    return flow3.way_in(doc, design) if doc is not None else None


def step(  # noqa: C901 — TD-3724
    store: StageStore,
    record: Mapping[str, Any] | None,
    f: EntryFacts,
    reach: Reach,
    room: stage_size.Room | None = None,
    *,
    copy: str | None | object = ANY,
    tries: dict[str, datetime] | None = None,
) -> Step:
    """Take `f.tid`'s one act this pass, if it has one. With `room`, whether an offer is within the team's size is read
    from it for the stage the offer would start in, and an offer made is taken from it (§4.9d *Sessions at once*).
    `copy` is the team's copy of its flow as its turn left it, which an offer's second look compares (§4.9c act 5).
    `tries` is the home's memory of each record's last landing tried, by its id, which this step reads and writes
    (§4.9c *A refused landing is said once*)."""
    s = reading_on(record, f)
    if s is None:
        return Step(f.tid, read=False)
    at = None
    if room is not None:
        at = offer_stage(record, s, f.doc)
        s = replace(s, within_size=room.stage_fits(at))
    if rests := _rests(record, f.tid, f.now, tries):
        s = replace(s, landing_rests=True)
    act = choose(record, s)
    if act == NUDGE and record is not None and s.holder is not None:
        h = s.holder
        got = stage_start.nudge_holder(
            reach.nudge,
            str(record["holder"]),
            h.rest,
            h.idle_for,
            "stage",
            f.tid,
            str(record.get("stage") or ""),
            disk=h.spell_stopped,
        )
        if got.get("skipped") != "build":  # writes nothing on the record, spends nothing (§4.9c act 4, TD-3459)
            return Step(f.tid, act=act, made=Made(True, str(got.get("answer") or "left")))
        s = replace(s, holder=cannot_nudge(h))  # no line reaches it: silent at the two hours, as the act's write reads
        act = choose(record, s)
    if reach.refusals is not None and (refused := reach.refusals.get(f.tid)) is not None:
        # forgotten for another act, an offer made or the hour over, never for a pass that takes no act: a full stage
        # or a team starting nothing says nothing of the refusal (§4.9c act 5)
        if f.now - refused[0] >= CLAIM_RETRY or (act is not None and act.name != "offer"):
            del reach.refusals[f.tid]
        else:
            # where room alone hides the offer, the refusal is read as it was, so one that stands comes to be told
            wanted = act or choose(record, replace(s, within_size=True))
            if wanted is not None and wanted.name == "offer":  # no session is started
                return Step(f.tid, act=wanted, made=Made(False, f"the claim was refused: {refused[1]}"))
    if act is None:
        return Step(f.tid, resting=rests)
    if act == stage_merge.MERGING and not f.gates:  # an unserved repo's gate is not run: it stays `merging` (TD-2936)
        return Step(f.tid)
    if act == LAND and tries is not None:
        tries[f.tid] = f.now
    try:
        made = _make(store, act, s, f, reach, copy)
    except StateMoved:
        log.info(
            "the stage act %s %s on %s found the state branch moved; it is chosen again", act.name, act.case, f.tid
        )
        return Step(f.tid, act=act, moved=True)
    except Exception as e:  # noqa: BLE001 — one entry's failure must not stop the pass over the others
        log.exception("the stage act %s %s on %s failed", act.name, act.case, f.tid)
        return Step(f.tid, act=act, made=Made(False, f"the act failed: {e}"))
    if act == LAND and made.made and tries is not None:  # landed: nothing left to rest
        tries.pop(f.tid, None)
    if made.moved:  # an offer's write moved: its started session is ended below, and no refusal counted
        log.info(
            "the stage act %s %s on %s found the state branch moved; it is chosen again", act.name, act.case, f.tid
        )
    if room is not None and at is not None and act.name == "offer" and (made.made or made.room is not None):
        room.take_stage(at)  # a start held for room keeps its place (§4.9 *Room on a host*, TD-2512)
    if act.name == "offer" and reach.refusals is not None:
        if made.claim_refused:
            reach.refusals[f.tid] = (f.now, made.claim_refused)
        elif made.made:
            reach.refusals.pop(f.tid, None)
    if not made.end:
        return Step(f.tid, act=act, made=made, moved=made.moved)
    try:
        if made.claim_refused and reach.end_refused is not None:
            reach.end_refused(made.end, stage_start.CLAIM_REFUSED + made.claim_refused)
        else:
            reach.end(made.end)
    except Exception:  # noqa: BLE001 — the act is written; the session left running is reported, never raised
        log.exception("ending %s after the stage act on %s failed", made.end, f.tid)
        return Step(f.tid, act=act, made=made, unended=made.end, moved=made.moved)
    return Step(f.tid, act=act, made=made, moved=made.moved)


@dataclass(frozen=True)
class TeamPass:
    """What one team's pass did. `seen` is the next pass's `before`; `unended` the stranded sessions that could not be
    ended, which stay in `seen` so the next pass tries again. `flow_unstored`: the team's flow copy could not be stored,
    so no entry was stepped, since a session's `ao stage end` reads that copy. `read` False: the records could not be
    read or the copy stored, so no entry had a reading this pass."""

    steps: tuple[Step, ...] = ()
    seen: tuple[str, ...] = ()
    unended: tuple[str, ...] = ()
    flow_unstored: bool = False
    read: bool = True
    finished: Mapping[str, str] = field(default_factory=dict)  # the next pass's `rested`
    left: str | None | object = (
        ANY  # the team's copy of its flow as its turn left it: the text stored, else the one read
    )
    ended: tuple[str, ...] = ()  # the next pass's `ended_before` (§4.9c act 5, TD-2679)
    # what the home's forget pass reads of a team whose records were read (§4.4 *What the stage passes tell it*,
    # TD-3025): every holder named (`Stranded.named`), and the ended sessions the pass will close, qualified
    holders: frozenset[str] = frozenset()
    closing: frozenset[str] = frozenset()
    # the open records' sweep's: the entries a stranded session names, and the entries it turned to, by number, which
    # the new entries' sweep turns to none of (§4.9 *The order a short room is shared in*, TD-2512)
    waiting: frozenset[int] = frozenset()
    turned: frozenset[int] = frozenset()


def _rank_order(e: Mapping[str, Any]) -> tuple[int, int, int]:
    """An entry's place in the pass's offers: its rank `order`, else after every ranked one, by id."""
    order = e.get("order")
    ranked = isinstance(order, int) and not isinstance(order, bool)
    tid = str(e.get("id"))
    return (0 if ranked else 1, order if ranked else 0, ledgerboard._num(tid) if TD_ID.fullmatch(tid) else 0)


def targets(records: Mapping[str, Mapping[str, Any]], entries: Iterable[Mapping[str, Any]], team: str) -> list[str]:
    """The entries `team`'s pass turns to: its open records, then each entry its lane may take that no open record
    names, in the rank's order (§4.9d *Sessions at once*, TD-2867): each entry's `order` from the ledger
    reading, an entry without one after those with one, by id, so the team's room goes to the highest-ranked first. A
    closed record does not hold its entry back, since a reopened entry is offered afresh, under the record's own key
    where the id is padded differently."""
    return open_targets(records, team) + new_targets(records, entries, team)


def open_targets(records: Mapping[str, Mapping[str, Any]], team: str) -> list[str]:
    """`team`'s open records, the first sweep's targets (§4.9 *The order a short room is shared in*)."""
    return [k for k, r in records.items() if TD_ID.fullmatch(k) and r.get("team") == team and not r.get("closed_at")]


def new_targets(
    records: Mapping[str, Mapping[str, Any]],
    entries: Iterable[Mapping[str, Any]],
    team: str,
    held_off: Collection[str] = (),
) -> list[str]:
    """Each entry `team`'s lane may take that no open record names, in the rank's order: the second sweep's targets.
    A live check of `held_off` is left for another home: one whose own copy has its build, or the one that saw the
    press it waited on (§4.4c)."""
    keys = {ledgerboard._num(k): k for k in records if TD_ID.fullmatch(k)}
    out: list[str] = []
    for e in sorted(entries, key=_rank_order):
        tid = str(e.get("id"))
        if not TD_ID.fullmatch(tid) or tid in held_off or not pickable_on(dict(e), team):
            continue
        key = keys.get(ledgerboard._num(tid))
        if key is None or records[key].get("closed_at"):
            out.append(key or tid)
    return out


def team_pass(
    store: StageStore,
    repo: RepoFacts,
    read: SessionsRead,
    reach: Reach,
    *,
    local: str,
    before: Collection[str] = (),
    rested: Mapping[str, str] | None = None,
    put: str | None = None,
    kept: str | None | object = ANY,
    tries: dict[str, datetime] | None = None,
    ended_before: Collection[str] = (),
    room: stage_size.Room | None = None,
) -> TeamPass:
    """One pass over `repo.team`'s entries: its open records' sweep, then its new entries' (`open_sweep`, `new_sweep`),
    with one `room` between them. A repo's pass runs the two sweeps apart, every team's open records before any team's
    new entries (`repo_pass`); this is the two together, for one team."""
    rooms: dict[str, stage_size.Room] = {} if room is None else {repo.team: room}
    first = open_sweep(
        store,
        repo,
        read,
        reach,
        local=local,
        before=before,
        rested=rested,
        put=put,
        kept=kept,
        tries=tries,
        ended_before=ended_before,
        rooms=rooms,
    )
    if not first.read:
        return first
    return joined(first, new_sweep(store, repo, reach, first, rooms.get(repo.team), tries=tries))


def read_rooms(
    store: StageStore,
    flows: Mapping[str, tuple[str | None, Collection[str]]],
    limits: Mapping[str, stage_size.Limits],
) -> dict[str, stage_size.Room]:
    """Each team's one `Room` for a repo's pass, read once as the pass begins (§4.9 *Room on a host*, TD-2512): from
    the team's open records and the run records of its audits in the flow its records run (`team_flow`), all of one
    tip, and apart from whether the team's entries can be read, so its audits take it even where its stage sweeps
    have no reading. A team whose records or runs cannot be read has no `Room`: its audits start none and settle no
    wait."""
    rooms: dict[str, stage_size.Room] = {}
    try:
        with store.reading():
            records = {k: r for k, r in store.seen().items() if isinstance(r, Mapping)}
            for team, numbers in limits.items():
                current, problems = flows.get(team, (None, ()))
                try:
                    flow = team_flow(current, problems, store.flow(team))
                    rooms[team] = stage_size.room(store, numbers, records, team, flow.doc if flow is not None else None)
                except (StateError, ValueError):
                    log.exception("the room of team %s could not be read", team)
    except (StateError, ValueError):
        log.exception("the stage records could not be read for the teams' room")
    return rooms


def open_sweep(  # noqa: C901 — TD-3724
    store: StageStore,
    repo: RepoFacts,
    read: SessionsRead,
    reach: Reach,
    *,
    local: str,
    before: Collection[str] = (),
    rested: Mapping[str, str] | None = None,
    put: str | None = None,
    kept: str | None | object = ANY,
    tries: dict[str, datetime] | None = None,
    ended_before: Collection[str] = (),
    rooms: dict[str, stage_size.Room] | None = None,
) -> TeamPass:
    """The first sweep over `repo.team`: its open records' acts. `read` was taken before this call, so a session an
    offer starts after it cannot read as stranded; the records are read under the store's lock. `put` is the flow text
    to store as the team's copy, written only now that the records written under the old copy have been read. The
    team's stranded sessions are ended here alone, and the entries they name are kept (`waiting`) for the new entries'
    sweep, which turns to none of them, nor to an entry this sweep turned to (`turned`). With `repo.limits`, the
    team's room is counted once a pass from the records and its audits' runs as read here, into `rooms` where it is
    not there already, and each sweep and the audits take from that one `Room` (§4.9 *Room on a host*, TD-2512).
    `kept` is the team's copy of its flow as the choice of the flow it runs (and of `put`) read it: where the
    records' span or `put`'s reads another, a Switch or another writer moved it since, so the team has no reading
    this pass and its flow is chosen again at the next (§4.9c *A write is made only over the tip its act read*).
    `ended_before` is the last pass's `ended`: an ended session no open record names, read so on both passes, is
    closed (§4.9c act 5, TD-2679). `tries` is the home's memory of each record's last landing tried (`step`)."""
    rooms = {} if rooms is None else rooms
    try:
        with store.locked():
            if kept is not ANY and store.flow(repo.team) != kept:
                raise StateMoved()
            records = {k: r for k, r in store.seen().items() if isinstance(r, dict)}
            turned = open_targets(records, repo.team)
            own = {tid: store.entry(tid) for tid in turned}  # each step's record, parsed for it alone
            found = stranded(
                read,
                records,
                repo.team,
                repo.doc,
                local=local,
                before=before,
                rested=rested,
                now=repo.now,
                holders=_other_holders(store, repo.team, repo.doc),
                lost=lost_ids(records),
                ended_before=ended_before,
            )
            # the room from the records and the audits' runs of one tip (§4.9c *The records are read once*)
            if repo.limits is not None and repo.team not in rooms:
                rooms[repo.team] = stage_size.room(store, repo.limits, records, repo.team, repo.doc)
    except StateMoved:
        log.info("the flow copy of team %s moved since its pass chose its flow; chosen again next pass", repo.team)
        return TeamPass(seen=tuple(before), finished=dict(rested or {}), read=False, ended=tuple(ended_before))
    except (StateError, ValueError):
        log.exception("the stage records of team %s could not be read", repo.team)
        return TeamPass(seen=tuple(before), finished=dict(rested or {}), read=False, ended=tuple(ended_before))
    room = rooms.get(repo.team)
    unended = []
    for address in found.end:
        try:
            reach.end(address)
        except Exception:  # noqa: BLE001 — a session left running is reported and tried again next pass
            log.exception("ending the stranded session %s failed", address)
            unended.append(address)
    for address in found.over if reach.finish is not None else ():
        try:
            reach.finish(address, found.finished[address])
        except Exception:  # noqa: BLE001 — as above
            log.exception("closing the finished session %s failed", address)
            unended.append(address)
    for address in found.close if reach.close_ended is not None else ():
        why = stage_start.FINISHED if found.ended[address] else stage_start.NO_HOLDER
        try:
            reach.close_ended(address, why)
        except Exception:  # noqa: BLE001 — logged; it is still ended and unnamed, so the next pass tries again
            log.exception("closing the ended session %s failed", address)
    ended = tuple(found.ended)
    if put is not None:
        try:
            store.put_flow(repo.team, put, over=kept, again=True)
        except StateMoved:
            log.info("the flow copy of team %s moved before its new copy was stored; chosen again next pass", repo.team)
            return TeamPass(seen=found.seen, finished=found.finished, unended=tuple(unended), read=False, ended=ended)
        except (StateError, ValueError):
            log.exception("the flow copy of team %s could not be stored", repo.team)
            return TeamPass(
                seen=found.seen,
                finished=found.finished,
                unended=tuple(unended),
                flow_unstored=True,
                read=False,
                ended=ended,
            )
    holders = found.named
    closing = frozenset(naming.qualify(a, local=local) for a in found.ended)
    left = put if put is not None else kept  # what an offer's second look compares the team's copy with (§4.9c act 5)
    waiting = frozenset(ledgerboard._num(str(read.sessions[a].lane[0])) for a in found.seen)
    steps = [_entry_step(store, repo, reach, tid, own[tid], room, left, tries) for tid in turned]
    return TeamPass(
        tuple(steps),
        found.seen,
        tuple(unended),
        finished=found.finished,
        left=left,
        ended=ended,
        holders=holders,
        closing=closing,
        waiting=waiting,
        turned=frozenset(ledgerboard._num(t) for t in turned),
    )


def new_sweep(
    store: StageStore,
    repo: RepoFacts,
    reach: Reach,
    first: TeamPass,
    room: stage_size.Room | None,
    *,
    tries: dict[str, datetime] | None = None,
) -> TeamPass:
    """The second sweep over `repo.team`: its new entries, in rank order, after every team's open records and the
    seats' jobs have had their turn (§4.9 *The order a short room is shared in*, TD-2512). The records are read again
    under the lock for its acts' reading alone; its targets are the entries pickable with no open record in that
    reading, less every entry the open sweep turned to (`first.turned`) and every entry a stranded session names
    (`first.waiting`), judged on the pass's older reading of the entries. Its room is the team's carried `Room`. Only
    its steps, and `read` False where the records could not be read again. `tries` is as `open_sweep`'s."""
    skip = first.turned | first.waiting
    try:
        with store.locked():
            records = {k: r for k, r in store.seen().items() if isinstance(r, dict)}
            found = new_targets(records, repo.entries, repo.team, repo.held_off)
            targets = [t for t in found if ledgerboard._num(t) not in skip]
            # each step's record, parsed for it alone; an entry with none has none
            own = {t: store.entry(t) if t in records else None for t in targets}
    except (StateError, ValueError):
        log.exception("the stage records of team %s could not be read for its new entries", repo.team)
        return TeamPass(read=False)
    steps = [_entry_step(store, repo, reach, t, own[t], room, first.left, tries) for t in targets]
    return TeamPass(tuple(steps))


def joined(first: TeamPass, second: TeamPass) -> TeamPass:
    """A team's two sweeps as one `TeamPass`: the open sweep's own fields, both sweeps' steps, read where both were."""
    return replace(first, steps=(*first.steps, *second.steps), read=first.read and second.read)


def _entry_step(
    store: StageStore,
    repo: RepoFacts,
    reach: Reach,
    tid: str,
    record: Mapping[str, Any] | None,
    room: stage_size.Room | None,
    left: str | None | object,
    tries: dict[str, datetime] | None = None,
) -> Step:
    """One entry's step; a failed read is no reading of this entry and never stops the sweep."""
    try:
        f = facts_on(repo, tid, record)
        return step(store, record, f, reach, room, copy=left, tries=tries) if f is not None else Step(tid, read=False)
    except Exception:  # noqa: BLE001 — a failed read is no reading of this entry and never stops the pass
        log.exception("reading the stage entry %s failed", tid)
        return Step(tid, read=False)


def _other_holders(store: StageStore, team: str, doc: Mapping[str, Any]) -> set[str]:
    """The holders the team pass reads beside its stage records, under its lock (§4.9c act 5, TD-2679): every open job
    record's `holder` (a closed one's `closed_holder` is no holder) and each audit run's the team's flow names that has
    one. A read that fails raises, so the team has no reading this pass."""
    out = {str(r["holder"]) for r in store.seen_jobs().values() if r.get("holder") and not r.get("closed_at")}
    for a in doc.get("audits") or []:
        if isinstance(a, Mapping) and a.get("name"):
            run = store.audit(team, flow3.key_of(a.get("name")))
            if isinstance(run, Mapping) and run.get("holder"):
                out.add(str(run["holder"]))
    return out


def addressed(read: SessionsRead, local: str) -> SessionsRead:
    """`read` as an entry's facts look a holder up. The home's graph keys a session here by its bare id, but a holder
    may be written `id@<local>`, the home's address form, which would read as a session on a node nobody read. So each
    session here is also found by that form, and `local` is among the nodes read. Only an entry's facts read this: the
    stranded test keeps one address per session, so it never ends one twice."""
    here = {a: s for a, s in read.sessions.items() if "@" not in a}
    return SessionsRead(
        {**read.sessions, **{f"{a}@{local}": s for a, s in here.items() if f"{a}@{local}" not in read.sessions}},
        read.read_nodes | {local},
        read.open_asks | {f"{a}@{local}" for a in read.open_asks if "@" not in a},
    )


def repo_facts(
    root: Path | str,
    ref: str,
    read: LedgerRead,
    *,
    person: str,
    team: str,
    now: datetime,
    flow: TeamFlow,
    entries: Iterable[dict[str, Any]],
    prs: Mapping[str, Any] | None,
    read_one: Callable[[int], Mapping[str, Any] | None],
    records: Mapping[str, Any],
    sessions: SessionsRead,
    checkouts: Mapping[str, Collection[str]],
    local: str,
    host_teams: Mapping[str, Any] | None,
    protected: Collection[str] | None,
    branches: Collection[str] = (),
    merging: Collection[str] = (),
    started: bool = False,
    within_size: bool = False,
    held_off: Collection[str] = (),
    named: Callable[[str], Mapping[str, Any] | None] | None = None,
    limits: stage_size.Limits | None = None,
    gates: bool = True,
    jobs: Collection[int] = (),
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None,
    moves_to: Collection[str] | None = None,
    there: Elsewhere = NOWHERE,
    index: LedgerIndex | None = None,
) -> RepoFacts | None:
    """`team`'s `RepoFacts` from what the pass read once. `prs` is the repo's pull request reading and `read_one` reads
    one by its number, asked for each open record's pull request the reading lacks; `records` are only for which those
    are. `sessions` must name as read only the nodes whose link has delivered its snapshot since it came up, and
    `checkouts` every node's checkouts of the repo, since a node left out is read as holding nothing. A team over its
    line on open pull requests is offered no new entry (`holds_new`); its entries already in a stage carry on. None:
    the pull requests could not be read, so no entry of the team can be told from one whose work is in flight.
    `limits` are the team's numbers, from which each offer's room is counted; without them `within_size` is taken as
    given. `jobs` are the pull requests the repo's open job records name (`stage_job.named_prs`). `moves_to` are the
    teams a `Team:` line can move an entry to, this home's and every listed home's (§4.4c); None, no homes' files
    read, is the ledger's declared names. `index` is `read`'s own, which a kept read must be given with."""
    wanted = sorted(
        {
            r["pr"]
            for r in records.values()
            if isinstance(r, Mapping) and isinstance(r.get("pr"), int) and not r.get("closed_at")
        }
    )
    rows = rows_of(prs, wanted, read_one)
    if rows is None:
        return None
    seen = addressed(sessions, local)
    return RepoFacts(
        root=root,
        ref=ref,
        read=read,
        person=person,
        team=team,
        now=now,
        doc=flow.doc,
        flow_text=flow.text,
        entries=tuple(entries),
        teams=teams_on(read) if moves_to is None else tuple(moves_to),
        rows=rows,
        held=held_read(rows, sessions, checkouts, local=local, there=there, repo=Path(root).name),
        jobs=jobs,
        branches=branches,
        protected=protected,
        seen_by=sessions,
        checkouts=checkouts,
        local=local,
        sessions=seen.sessions,
        read_nodes=seen.read_nodes,
        open_asks=seen.open_asks,
        merging=merging,
        was=flow.was,
        named=named,
        may_start=started,
        holds_new=over_line(host_teams, team),
        within_size=within_size,
        limits=limits,
        gates=gates,
        disk_full=disk_full,
        there=there,
        held_off=frozenset(held_off),
        ledger_index=index,
    )


# a team's flow as `repo_pass`'s `flows` holds it where git could not read what its repo sets of it: neither passing nor
# failing, so the team runs its copy and nobody is told (§4.9c *Settings git could not read are neither none nor wrong*,
# TD-3160). Any other flow with no text is one that fails, which the person is told of
UNREAD: tuple[str | None, tuple[str, ...]] = (None, ("its repo's settings of it could not be read",))


@dataclass
class RepoState:
    """What one repo's passes keep from one to the next: each team's stranded sightings, the next pass's `before`, and
    the flow problems the person was last told of, so a flow failing the same way is told once."""

    seen: dict[str, tuple[str, ...]] = field(default_factory=dict)
    finished: dict[str, Mapping[str, str]] = field(default_factory=dict)  # by team: each finished session's idle stamp
    ended: dict[str, tuple[str, ...]] = field(default_factory=dict)  # by team: the ended sessions nothing named
    told: dict[str, tuple[str, ...]] = field(default_factory=dict)
    spells: dict[tuple[str, str], Spell] = field(default_factory=dict)  # by (team, entry): an act refused alike
    tries: dict[str, datetime] = field(default_factory=dict)  # by entry: when its stage record's landing was last tried
    refusals: dict[str, tuple[datetime, str]] = field(default_factory=dict)  # by entry: `Reach.refusals`


STANDING_PASSES = 3  # a refusal the same on this many passes running, over at least STANDING_SPAN, is standing
STANDING_SPAN = timedelta(minutes=10)


@dataclass
class Spell:
    """One entry's run of passes whose act was refused with the same reason: since when, how many, and whether the
    person has been told of it."""

    team: str
    act: str
    why: str
    since: datetime
    passes: int = 1
    told: bool = False


@dataclass(frozen=True)
class Refusal:
    """A refusal newly standing, for the person to be told once (§4.9c *A refusal that stands*)."""

    tid: str
    team: str
    act: str
    why: str
    since: datetime


def note_refusals(state: RepoState, team: str, steps: Iterable[Step], now: datetime) -> list[Refusal]:
    """Each refused act among `team`'s `steps` counted into its entry's spell, and the spells newly standing. A made
    act, no act, or a refusal for another act or reason ends the spell (the last starting one of its own); a step with
    no reading, or one held for room, leaves it as it was; an entry the pass did not turn to has its spell dropped, so
    it is called once a team over both sweeps' steps."""
    out: list[Refusal] = []
    stepped: set[str] = set()
    for s in steps:
        stepped.add(s.tid)
        if not s.read or s.moved or s.resting:  # a moved act is no refusal, nor a landing at rest: the spell stands
            continue
        if s.made is not None and s.made.room is not None:  # held for room: no refusal, its spell as it was (TD-2512)
            continue
        refused = s.act is not None and s.made is not None and not s.made.made
        if not refused:
            state.spells.pop((team, s.tid), None)
            continue
        act = f"{s.act.name} ({s.act.case})" if s.act.case else str(s.act.name)  # type: ignore[union-attr]
        why = s.made.why or "no reason given"  # type: ignore[union-attr]
        spell = state.spells.get((team, s.tid))
        if spell is None or (spell.act, spell.why) != (act, why):
            state.spells[(team, s.tid)] = Spell(team, act, why, now)
            continue
        spell.passes += 1
        if not spell.told and spell.passes >= STANDING_PASSES and now - spell.since >= STANDING_SPAN:
            spell.told = True
            out.append(Refusal(s.tid, team, act, why, spell.since))
    for key in [k for k in state.spells if k[0] == team and k[1] not in stepped]:
        del state.spells[key]
    return out


@dataclass(frozen=True)
class RepoPass:
    """What one repo's pass did. `unread`: the teams with no reading this pass. `tell`: the teams whose flow has newly
    stopped passing its check, with its problems, for the person to be told once. `swept`: closed records moved to their
    closed copies. `refused`: the entries whose act's refusal has newly come to stand, for the person to be told once
    each. `jobs`: the built-in seats' steps, where the caller read them (`stage_tick.run`); `audits` its audits' steps,
    a rested one for the person to be told once (`AuditStep.tell`)."""

    teams: Mapping[str, TeamPass] = field(default_factory=dict)
    unread: tuple[str, ...] = ()
    tell: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    swept: tuple[str, ...] = ()
    refused: tuple[Refusal, ...] = ()
    jobs: Mapping[str, Any] = field(default_factory=dict)  # by seat: its job steps (`stage_job_tick.run`), or None
    audits: tuple[Any, ...] = ()  # each audit's step (`stage_audit_pass.audit_pass`), where the caller read them
    # what each open decided line's job waits on, by its eight hex digits, for rule 13 (`stage_job_tick.board_waits`,
    # TD-2539); None where the jobs' pass did not read them
    board_waits: Mapping[str, Any] | None = None
    # what each open pull request's work waits on, by its number as text, for rule 13 (`stage_job_tick.pr_waits`,
    # TD-3152), read once every sweep is done; None where the records or the pull requests were not read
    pr_waits: Mapping[str, Any] | None = None
    # the entries whose work has begun, `{<id>: {by, …, why}}` (`stage_tick.run`, §4.4 *Work already begun is counted
    # apart*), read once every sweep is done; None where the records or the pull requests were not read
    taken: Mapping[str, Mapping[str, Any]] | None = None
    # the entries whose offer the home refused a claim within `CLAIM_RETRY`, `{<id>: why}` (§4.9c act 5, TD-4130)
    start_refused: Mapping[str, str] | None = None
    # what the explainer's records draw on a card, by entry (`stage_explain.published`, §4.9i, TD-4168); None where
    # they could not be read, so the home keeps its last
    explained: Mapping[str, Any] | None = None
    # what the job and audit records that wait on the person draw (`stage_notices.notices`, §4.4b, TD-3599); None
    # where they were not read
    notices: list[dict[str, Any]] | None = None
    # the forget pass's reading (§4.4 *What the stage passes tell it*, TD-3025): `{team: TeamPass}` for each team whose
    # pass read its records whole (`read: true`), from which its `holders` and `closing` are read; none for another
    holds: Mapping[str, TeamPass] = field(default_factory=dict)
    # what the pass held for room, settled and did not read (§4.9 *What waits is said*, TD-2512), made by
    # `stage_tick.run` from every sweep: each start held `{ref, scope, room}`; the refs whose own step had no reading;
    # and the refs read and not held with the scopes read in full (`team:<t>`, `audits:<t>`, `jobs:<seat>`)
    held: tuple[Mapping[str, Any], ...] = ()
    unread_refs: tuple[str, ...] = ()
    settled: tuple[str, ...] = ()


@dataclass
class Carry:
    """What a repo's pass carries from its open records' sweep to its new entries' (`repo_pass`'s `which`): each team's
    one `Room` for the pass, which the audits take too, and each team read in the first sweep with its facts, its
    reach and its first sweep's pass; the teams unread and the flows to tell of."""

    rooms: dict[str, stage_size.Room] = field(default_factory=dict)
    teams: dict[str, tuple[RepoFacts, Reach, TeamPass]] = field(default_factory=dict)
    unread: list[str] = field(default_factory=list)
    tell: dict[str, tuple[str, ...]] = field(default_factory=dict)


FactsFor = Callable[[str, TeamFlow, Mapping[str, Any]], RepoFacts | None]


def repo_pass(  # noqa: C901 — TD-3724
    store: StageStore,
    state: RepoState,
    flows: Mapping[str, tuple[str | None, Collection[str]]],
    facts: FactsFor,
    read: SessionsRead,
    reach: Callable[[str, Mapping[str, Any]], Reach],
    *,
    local: str,
    now: datetime | None = None,
    which: str = "all",
    carry: Carry | None = None,
    ours: Callable[[], bool] | None = None,
) -> RepoPass:
    """One pass over a repo's teams. `flows` holds each team's flow as read now (None: unreadable) and its check's
    problems, or `UNREAD`; `facts` makes a team's `RepoFacts` from the flow it runs and the records (`repo_facts`, its
    reads bound);
    `reach` gives a team its `Reach` from the flow it runs, the last good copy while its flow fails. A team's flow copy
    is read before its pass, so the flow its records were written under is known before the copy is replaced. The
    person is told of a failing flow once, until it passes again, a pass that could not read it in between changing
    nothing of that, and the closed records are swept once for the repo,
    after its teams.

    The pass is two sweeps (§4.9 *The order a short room is shared in*, TD-2512): every team's open records (`which`
    `open`), then every team's new entries (`new`), between which the caller takes the seats' jobs; `carry` holds what
    the first leaves the second, each team's one `Room` among it. `all` is the two at once. The refusals are noted once
    a team over both sweeps' steps, after the second, which returns the whole pass; the first returns its own teams."""
    carry = Carry() if carry is None else carry
    at = now or datetime.now(UTC)
    if which in ("open", "all"):
        for gone in set(state.seen) - set(flows):
            del state.seen[gone]
        for gone in set(state.finished) - set(flows):
            del state.finished[gone]
        for gone in set(state.ended) - set(flows):
            del state.ended[gone]
        for gone in set(state.told) - set(flows):
            del state.told[gone]
        for key in [k for k in state.spells if k[0] not in flows]:
            del state.spells[key]
        try:
            records = {k: r for k, r in store.seen().items() if isinstance(r, Mapping)}
        except Exception:  # noqa: BLE001 — no records read is only no pull requests read by number
            log.exception("the stage records could not be read for their pull requests")
            records = {}
        for team, (current, problems) in flows.items():
            try:
                got = _repo_team(store, state, team, current, problems, facts, records, read, reach, carry, local=local)
            except Exception:  # noqa: BLE001 — one team's failure is that team's and never stops the others' passes
                log.exception("the stage pass of team %s failed", team)
                got = None
            if got is None:
                carry.unread.append(team)
        if which == "open":
            return RepoPass({t: p for t, (_r, _x, p) in carry.teams.items()}, tuple(carry.unread), dict(carry.tell))
    done: dict[str, TeamPass] = {}
    refused: list[Refusal] = []
    for team, (repo, got_reach, first) in carry.teams.items():
        if first.read:
            try:
                first = joined(
                    first, new_sweep(store, repo, got_reach, first, carry.rooms.get(team), tries=state.tries)
                )
            except Exception:  # noqa: BLE001 — as the first sweep: one team's failure is that team's
                log.exception("the new entries' sweep of team %s failed", team)
                first = replace(first, read=False)
        done[team] = first
        if first.read:  # a team pass with no reading neither counts nor ends a run
            refused += note_refusals(state, team, first.steps, at)
    try:
        swept = tuple(stage_make.sweep_closed(store, now, ours))
    except Exception:  # noqa: BLE001 — a failed sweep is tried again next pass and never fails this one
        log.exception("the closed stage records could not be swept")
        swept = ()
    holds = {team: got for team, got in done.items() if got.read}
    return RepoPass(done, tuple(carry.unread), dict(carry.tell), swept, tuple(refused), holds=holds)


def _repo_team(
    store: StageStore,
    state: RepoState,
    team: str,
    current: str | None,
    problems: Collection[str],
    facts: FactsFor,
    records: Mapping[str, Any],
    read: SessionsRead,
    reach: Callable[[str, Mapping[str, Any]], Reach],
    carry: Carry,
    *,
    local: str,
) -> TeamPass | None:
    """One team's turn in `repo_pass`'s first sweep: its flow chosen and told, then its open records' sweep, kept in
    `carry` for the second. None: no reading of the team."""
    tell = carry.tell
    try:
        kept = store.flow(team)
    except (StateError, ValueError):
        log.exception("the flow copy of team %s could not be read", team)
        return None
    flow = team_flow(current, problems, kept)
    failing = flow.problems if flow is not None else tuple(problems) or ("the flow could not be read",)
    if (current, tuple(problems)) == UNREAD:  # what was told stands as it was
        log.warning(
            "team %s's flow: %s this pass, so it %s",
            team,
            UNREAD[1][0],
            "runs its copy" if flow is not None else "waits for the next, having no copy",
        )
    elif failing:
        if state.told.get(team) != failing:
            tell[team] = state.told[team] = failing
    else:
        state.told.pop(team, None)
    repo = facts(team, flow, records) if flow is not None else None
    if flow is None or repo is None:
        return None
    got_reach = replace(reach(team, flow.doc), refusals=state.refusals)
    got = open_sweep(
        store,
        repo,
        read,
        got_reach,
        local=local,
        before=state.seen.get(team, ()),
        rested=state.finished.get(team),
        put=flow.put,
        kept=kept,
        tries=state.tries,
        ended_before=state.ended.get(team, ()),
        rooms=carry.rooms,
    )
    state.seen[team] = got.seen
    state.finished[team] = got.finished
    state.ended[team] = got.ended
    carry.teams[team] = (repo, got_reach, got)
    return got
