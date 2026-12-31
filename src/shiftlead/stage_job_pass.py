"""One built-in seat's pass over its jobs (design §4.9d *How each one runs*, TD-2053).

`reading_on` makes a job's `JobReading` from what the pass read once (`JobFacts`): whether its object still asks, the
state of a board answer's or a `carry` job's own pull request, its team, its holder, and whether the seat already
runs a job session. `seat_pass` takes one act on each of the seat's jobs, by `stage_job.choose`, and writes it
by `stage_job_make.make`: the records already open first, then the objects with none, in `stage_job.order`'s order.
**Each seat runs one job session at a time in a repo**, so once an offer this pass started one, no other job of the
seat is offered until the next. A job with no reading this pass (its pull request's row missing, its holder's node not
read, its team's flow not read) is left as it is. A record standing at one of its flow's review stages is offered
that stage's session here too, which no job session of the seat holds back (`stage_job`); `stage_job_tick` calls this.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any

from sessionorc.models import Session, is_ended, normalize_ref
from shiftlead import flow3, stage_job, stage_job_make, stage_start
from shiftlead.stage_acts import cannot_nudge
from shiftlead.stage_fetch import judged_files
from shiftlead.stage_job import SEATS, JobAct, JobReading
from shiftlead.stage_job_make import JobReach
from shiftlead.stage_job_start import job_stage, lane_of
from shiftlead.stage_make import Made
from shiftlead.stage_read import holder_on, nothing_to_read_on
from shiftlead.stage_work import RowIndex
from shiftlead.stagerecord import StageStore, StateError, StateMoved

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobFacts:
    """What the pass read for a repo's jobs.

    `live` holds the key of each object that still asks for its job: a decided board line still open and decided, a
    moved repo's entry on whose gate an answer still stands, a
    pull request still open (`live_keys`). `rows` are the repo's pull requests, open and recently merged or closed, and
    must hold each open board answer's own (`stage_fetch.rows_of`, its `wanted`), else that job has no reading.
    `sessions` the
    sessions by address, of the nodes in `read_nodes`, and `open_asks` those with an open ask of their own. `started`
    the repo's started teams and `docs` each one's flow; `may_start` whether the first of them may start a session.
    `root` is the repo, whose pull request files an `only-when` review stage is judged on, and `protected` its
    protected files (`stage_fetch.protected_at`; None: not read, so every such stage keeps its review)."""

    now: datetime
    live: Collection[str]
    rows: tuple[Mapping[str, Any], ...] = ()
    sessions: Mapping[str, Session] = field(default_factory=dict)
    read_nodes: Collection[str] = ()
    open_asks: Collection[str] = ()
    started: Collection[str] = ()
    docs: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    may_start: bool = False
    root: Path | str | None = None
    protected: Collection[str] | None = None
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None  # the hosts' full disk spells (§4.6, TD-3461)

    @cached_property
    def index(self) -> RowIndex:
        """`rows`, indexed once for every walk over all the entries."""
        return RowIndex(self.rows)

    @property
    def first_started(self) -> str | None:
        return min(self.started) if self.started else None


def live_keys(
    orders: Iterable[Mapping[str, Any]],
    rows: Iterable[Mapping[str, Any]],
    jobs: Mapping[str, Mapping[str, Any]] | None = None,
) -> frozenset[str]:
    """`JobFacts.live` from a repo reading's work orders (`teamrun.work_orders`, the board's open decided lines) and its
    pull request rows. A pull request is live while it is open, whoever holds it: its job's own session claims it. An
    open `carry` job of `jobs` is live until its own pull request reads merged, whatever its object reads, which is
    closed from the start."""
    rows = tuple(rows)
    out = set()
    for o in orders:
        if key := stage_job.order_key(o):
            out.add(key)
    for r in rows:
        num = r.get("number")
        if r.get("state") == "open" and isinstance(num, int) and not isinstance(num, bool):
            out.add(f"pr-{num}")
    merged = {r.get("number") for r in rows if r.get("state") == "merged"}
    for key, record in (jobs or {}).items():
        if record.get("kind") != stage_job.CARRY or record.get("closed_at"):
            continue
        if record.get("pr") in merged:
            out.discard(key)
        else:
            out.add(key)
    return frozenset(out)


def _session(f: JobFacts, holder: str) -> tuple[bool, Session | None]:
    """Whether `holder`'s node was read, and its session (None: gone)."""
    _, at, node = holder.partition("@")
    if at and node not in f.read_nodes:
        return False, None
    return True, f.sessions.get(holder)


def busy(record: Mapping[str, Any], f: JobFacts) -> bool:
    """Whether `record`'s holder is a job session still running, or one whose node was not read, which may be. A record
    past the job's stage, in its team's flow, is held by that stage's session, which is no job session of the seat."""
    holder = str(record.get("holder") or "")
    if not holder or record.get("closed_at") or record.get("waits"):
        return False
    doc = f.docs.get(str(record.get("team")))
    if record.get("stage") is not None and doc is not None and record["stage"] != job_stage(doc):
        return False  # a flow not read may be at the job's stage: read as busy, so no second session starts
    read, s = _session(f, holder)
    return not read or (s is not None and not is_ended(s))


def _stage_known(record: Mapping[str, Any], doc: Mapping[str, Any]) -> bool:
    """Whether the record's stage is one a job stands at in its team's flow: the job's own, or a review stage. One
    that is no longer either (gone, or changed to another kind) reads as its stage gone."""
    stage, own = record.get("stage"), job_stage(doc)
    if stage is None or stage == own:
        return True
    if own is None:
        return False  # no stage takes other entries, so no job's session could end: read as its stage gone
    return any(
        isinstance(st, Mapping) and flow3.key_of(st.get("name")) == stage and st.get("does") == "review"
        for st in doc.get("stages") or []
    )


def reading_on(record: Mapping[str, Any] | None, key: str, f: JobFacts, *, seat_busy: bool) -> JobReading | None:
    """The `JobReading` of the job `key` (`record` None: an object with no record yet). None: no reading this pass —
    its own pull request's row, its holder's node or its team's flow was not read."""
    common = {"live": key in f.live, "first_started": f.first_started, "may_start": f.may_start, "seat_busy": seat_busy}
    if record is None or record.get("closed_at"):
        return JobReading(**common)
    team = str(record.get("team") or "")
    own_pr = None
    own = record.get("seat") == "board-answers" or record.get("kind") == stage_job.CARRY
    if key in f.live and own and isinstance(record.get("pr"), int):
        row = next((r for r in f.rows if r.get("number") == record["pr"]), None)
        own_pr = row.get("state") if row else None
        if own_pr not in ("open", "merged", "closed"):
            return None
    doc = f.docs.get(team)
    if doc is None and record.get("stage") is not None:
        return None
    holder = None
    if h := str(record.get("holder") or ""):
        read, s = _session(f, h)
        if not read:
            return None
        ref = normalize_ref(lane_of(record))  # a claim's row holds it so, where a ledger may write `TD-8`
        holder = holder_on(s, ref, f.now, open_ask=h in f.open_asks, disk_full=f.disk_full)
    head, nothing = None, False
    if doc is not None and f.root is not None and not record.get("holder") and not record.get("waits"):
        head, files = judged_files(f.root, record, doc, f.rows, f.protected)
        nothing = nothing_to_read_on(record, doc, head, head, files, f.protected)
    return JobReading(
        nothing_to_read=nothing,
        head=head,
        own_pr=own_pr,
        team_started=team in f.started,
        at_job_stage=record.get("stage") in (None, job_stage(doc or {})),
        stage_known=_stage_known(record, doc or {}),
        holder=holder,
        job_stage=job_stage(doc or {}),
        **common,
    )


@dataclass(frozen=True)
class JobStep:
    """What one job's turn did, as `stage_pass.Step` says of an entry's."""

    key: str
    read: bool = True
    act: JobAct | None = None
    made: Made | None = None
    unended: str | None = None


def _object_of(key: str) -> str | int:
    kind, _, obj = key.partition("-")
    return int(obj) if kind == "pr" else obj


def step(  # noqa: C901 — TD-3724
    store: StageStore,
    seat: str,
    key: str,
    record: Mapping[str, Any] | None,
    f: JobFacts,
    reach: JobReach,
    *,
    asked_at: str | stage_job.PrObject | stage_job.AnswerObject,
    seat_busy: bool,
    ours: Callable[[], bool] | None = None,
) -> JobStep:
    """Take the job `key`'s one act this pass, if it has one. `asked_at` is the seat's trigger's value for the key:
    when its object asked, for a pull request its order's kind, which a new record keeps, and for an answered entry
    its `need`, which each offer keeps."""
    s = reading_on(record, key, f, seat_busy=seat_busy)
    if s is None:
        return JobStep(key, read=False)
    if record is not None and isinstance(asked_at, stage_job.AnswerObject):
        s = replace(s, answered_again=stage_job.answered_again(record, asked_at.need))
    act = stage_job.choose(record, s)
    if act is not None and act.name == "nudge" and record is not None and s.holder is not None:
        h = s.holder
        got = stage_start.nudge_holder(
            reach.nudge, str(record["holder"]), h.rest, h.idle_for, "job", key, disk=h.spell_stopped
        )
        if got.get("skipped") != "build":  # writes nothing on the record, spends nothing (§4.9c act 4, TD-3459)
            return JobStep(key, act=act, made=Made(True, str(got.get("answer") or "left")))
        s = replace(s, holder=cannot_nudge(h))  # no line reaches it: silent at two hours, as the act's write reads
        act = stage_job.choose(record, s)
    if act is None:
        return JobStep(key)
    team = str(record["team"]) if record is not None and not record.get("closed_at") else f.first_started
    if team is None:
        return JobStep(key)  # a new job with no started team to run under: Offer's own condition, read again
    try:
        pr = asked_at if isinstance(asked_at, stage_job.PrObject) else None
        answer = asked_at if isinstance(asked_at, stage_job.AnswerObject) else None
        unheld = record is None or record.get("closed_at") or not record.get("team")
        made = stage_job_make.make(
            store, key, act, s, reach, seat=seat, obj=_object_of(key), team=team, doc=f.docs.get(team),
            ours=ours if unheld else None,
            opened_at=stage_job.since_of(asked_at), kind=pr.kind if pr else "", reason=pr.reason if pr else "",
            asked={**answer.need, "title": answer.title} if answer else None,
        )  # fmt: skip
    except StateMoved:  # nothing was written: the act is chosen again at the next pass (§4.9c)
        log.info("the job act %s %s on %s found the state branch moved; it is chosen again", act.name, act.case, key)
        return JobStep(key, act=act)
    except Exception as e:  # noqa: BLE001 — one job's failure must not stop the pass over the others
        log.exception("the job act %s %s on %s failed", act.name, act.case, key)
        return JobStep(key, act=act, made=Made(False, f"the act failed: {e}"))
    if made.moved:  # an offer's write moved: its started session is ended below, and the act chosen again
        log.info("the job act %s %s on %s found the state branch moved; it is chosen again", act.name, act.case, key)
    if not made.end:
        return JobStep(key, act=act, made=made)
    try:
        reach.end(made.end)
    except Exception:  # noqa: BLE001 — the act is written; the session left running is reported, never raised
        log.exception("ending %s after the job act on %s failed", made.end, key)
        return JobStep(key, act=act, made=made, unended=made.end)
    return JobStep(key, act=act, made=made)


def _started_one(got: JobStep) -> bool:
    """Whether the step started a job session: an offer, or an offer again but the second loss's, to the person. A
    review stage's session on a job is no job session of the seat. One held for room counts as started, so the seat's
    other jobs wait behind it (§4.9 *Room on a host*, TD-2512)."""
    act = got.act
    if act is None or act.review or not (got.made and (got.made.made or got.made.room is not None)):
        return False
    return act.name == "offer" or (act.name == "offer-again" and act.case != "to-person")


def seat_pass(
    store: StageStore,
    seat: str,
    objects: Mapping[str, str | stage_job.PrObject | stage_job.AnswerObject],
    f: JobFacts,
    reach: JobReach,
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    ours: Callable[[], bool] | None = None,
) -> tuple[JobStep, ...] | None:
    """One pass over `seat`'s jobs. `objects` is the seat's trigger (`stage_job.board_objects` or `pr_objects`): each
    object's key and when it asked (a pull request's a `PrObject`, its kind with it). Every open record of the seat
    takes its act, those waiting for a job session in `stage_job.order`'s order, then each object with no open record,
    a sync's first, else oldest first; while a job session of the seat is live, or once this pass started one, no
    other is offered. None: the records could not be read."""
    if seat not in SEATS:
        raise ValueError(f"a job's seat is one of {SEATS}, not {seat!r}")
    try:
        with store.reading():
            records = {k: r for k, r in store.seen_jobs().items() if isinstance(r, dict) and r.get("seat") == seat}
            # each step's record, parsed for it alone: an open one's, and a closed one's whose object came back
            own = {k: store.job(k) for k, r in records.items() if k in objects or not r.get("closed_at")}
    except (StateError, ValueError):
        log.exception("the job records of seat %s could not be read", seat)
        return None
    # another home's open job, or one of a team nobody lists, is left as it is, its object no job of this home's
    theirs = {k for k, r in records.items() if not r.get("closed_at") and elsewhere(r.get("team"))}
    objects = {k: o for k, o in objects.items() if k not in theirs}
    opened = {k: r for k, r in records.items() if not r.get("closed_at") and k not in theirs}
    first = f.first_started
    syncs = [k for k, o in objects.items() if isinstance(o, stage_job.PrObject) and o.kind == "sync"]
    queued = stage_job.order(opened.values(), objects, job_stage(f.docs.get(first) or {}) if first else None, syncs)
    rest = sorted((k for k in opened if k not in queued), key=lambda k: (str(opened[k].get("entered_at") or ""), k))
    running = any(busy(r, f) for r in opened.values())
    steps = []
    for key in [*rest, *queued]:
        record = own.get(key)
        mine = record is not None and key in opened and busy(record, f)
        got = step(
            store, seat, key, record, f, reach, asked_at=objects.get(key, ""), seat_busy=running and not mine, ours=ours
        )
        running = running or _started_one(got)
        steps.append(got)
    return tuple(steps)
