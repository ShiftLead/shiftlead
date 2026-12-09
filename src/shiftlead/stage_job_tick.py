"""The two built-in seats' passes over their jobs as the tick takes them (design §4.9d *How each one runs*, TD-2053).

`run` is called by `stage_tick.run` after the repo's teams' pass, with the parts of the home's repo reading the jobs
read: its work orders (the board's open decided lines), its pull request orders, its boards and its pull request rows.
It makes each seat's trigger (`stage_job.board_objects`, `pr_objects`), one `JobFacts`, and takes
`stage_job_pass.seat_pass` for each seat. `reach_for` is how a job's act reaches the world: its session launched by
`stage_job_start.launch` on the seat's model (`builtinstore`, the set the repo uses) and created through the host
agent, its claim on the job's work order, and the home's plain board line (`board.add`) and its close.

Once both seats have passed, each job that waits `merging` has its merge made (`stage_job_merge.run`), with the
repo's one gate and land the teams' pass keeps.

A job is offered only while a team of the repo is started (`stage_start.team_started`, the home's started mark,
TD-2065), and no team is marked before the cut-over.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sessionorc import board, builtinstore, workorders
from sessionorc import settings as settings_mod
from shiftlead import (
    flow3,
    stage_audit,
    stage_job,
    stage_job_merge,
    stage_job_pass,
    stage_job_start,
    stage_pass,
    stage_start,
)
from shiftlead import org as orgmod
from shiftlead.stage_fetch import SessionsRead, held_read
from shiftlead.stage_job_make import JobReach
from shiftlead.stage_job_pass import JobFacts, JobStep
from shiftlead.stage_merge import Gate, Head, Land
from shiftlead.stage_read import pickable_on
from shiftlead.stagerecord import StageStore, StateError

log = logging.getLogger(__name__)


def lines_open(boards: Mapping[str, Any] | None) -> frozenset[str] | None:
    """The eight hex digits of each open item on the repo's board (`workorders.read_boards`), the form a job keeps its
    `person_line` in. None: the board could not be read."""
    if not isinstance(boards, Mapping) or "error" in boards:
        return None
    out = set()
    for b in boards.get("boards") or []:
        for item in (b.get("items") or []) if isinstance(b, Mapping) else []:
            key = str(item.get("key") or "") if isinstance(item, Mapping) else ""
            if key.startswith(workorders.PREFIX):
                out.add(key[len(workorders.PREFIX) :])
    return frozenset(out)


def line_text(record: Mapping[str, Any], reason: str) -> str:
    """The home's plain board line for a job sent to the person: the seat, the line or pull request, and the reason."""
    seat = stage_job_start.SEAT_WORDS.get(str(record.get("seat")), str(record.get("seat")))
    lane = stage_job_start.lane_of(record)
    return f"The built-in seat for {seat} stopped on {lane}: {reason}. Close this line to have it offered again."


def home_line(
    root: Path, today: Callable[[], str] = lambda: date.today().isoformat()
) -> Callable[[Mapping[str, Any], str], str | None]:
    """The writer of the home's plain board line for a job sent to the person (`board.add`): it returns the line's
    eight hex digits, the form a job keeps its `person_line` in, or None."""

    def line(record: Mapping[str, Any], reason: str) -> str | None:
        got = board.add(root, line_text(record, reason), today())
        key = str(got.get("key") or "")
        return key[len(workorders.PREFIX) :] if key.startswith(workorders.PREFIX) else None

    return line


def reach_for(
    call: Callable[..., Any],
    org: Callable[[], orgmod.Org | None],
    root: Path,
    repo: str,
    *,
    local: str,
    hosts: Mapping[str, str],
    docs: Mapping[str, Mapping[str, Any]],
    flows_at: Mapping[str, tuple[str, Path | None]] | None = None,
    settings: Callable[[], Mapping[str, Any] | None] = settings_mod.read,
    today: Callable[[], str] = lambda: date.today().isoformat(),
    looks: Mapping[str, Callable[[], str | None]] | None = None,
    room_out: dict[str, dict[str, Any]] | None = None,
) -> JobReach:
    """A `JobReach` through the host agent's `call`. A job's session launches on the host of its record's team
    (`hosts`, each team's `host`, the home where none), from that team's flow (`docs`), on the seat's model from the
    built-in set the repo uses; a record standing at one of the flow's review stages starts that stage's session
    instead, on the stage's model, its own brief read from the flow's place and directory (`flows_at`, by team; a
    standard brief alone where none is given). A team the org does not define starts nothing. `looks` is each team's
    second look (`stage_tick.second_look`), which a job's offer takes once its session is created (§4.9c act 5); a team
    with none reads as moved, so nothing is written for it, and with no `looks` at all no second look is taken.
    `room_out` is the repo pass's hosts that refused a start for room, shared with its stages' and audits' starts, and
    a start after an end that freed its live holder (`freed`) is not held by it (§4.9 *Room on a host*, TD-2512)."""

    def start(record: Mapping[str, Any], came: str | None, freed: bool = False) -> str | None:
        read = org()
        team = str(record.get("team") or "")
        teamdef = read.teams.get(team) if read is not None else None
        doc = docs.get(team)
        if read is None or teamdef is None or doc is None:
            return None
        host = hosts.get(team) or local
        if record.get("stage") is not None and record.get("stage") != stage_job_start.job_stage(doc):
            place, flow_dir = (flows_at or {}).get(team, ("package", None))
            got = stage_job_start.review_launch(
                read, teamdef, dict(doc), record, host=host, here=local, came=came, place=place, flow_dir=flow_dir
            )
        else:
            sdoc = settings() or {}
            name = builtinstore.repo_set(sdoc, repo)
            model = builtinstore.model(builtinstore.sets(sdoc)[name], str(record["seat"]))
            got = stage_job_start.launch(
                read, teamdef, dict(doc), record, model, host=host, here=local, came=came, on_set=name
            )
        made = stage_start.start(call, read, teamdef, got, room_out=room_out, freed=freed)
        return stage_start.holder_of(got, made) if made else None

    def close_line(line_id: str) -> None:
        board.write_back(root, None, "", "done", key=f"{workorders.PREFIX}{line_id}", why="its job's object is gone")

    return JobReach(
        start=start,
        claim=lambda holder, ref: stage_start.claim(call, holder, ref),
        line=home_line(root, today),
        close_line=close_line,
        end=lambda holder: stage_start.end(call, holder, "its job record no longer names it", ask=True),
        look=_look_of(looks) if looks is not None else None,
    )


def _look_of(looks: Mapping[str, Callable[[], str | None]]) -> Callable[[Mapping[str, Any]], str | None]:
    """A job's second look, by its record's team (§4.9c act 5)."""

    def look(record: Mapping[str, Any]) -> str | None:
        team = str(record.get("team") or "")
        got = looks.get(team)
        return got() if got is not None else f"team {team}'s flow was not read this pass"

    return look


def board_waits(
    records: Mapping[str, Mapping[str, Any]],
    orders: Iterable[Mapping[str, Any]],
    f: JobFacts,
    *,
    local: str,
    cannot: Callable[[], str | None],
) -> dict[str, dict[str, Any]]:
    """What each open decided line's job waits on, for rule 13 (design §4.9e *Rule 13*, TD-2539), by the line's eight
    hex digits: `{why: person}` for a record that waits on the person (not reported), `{why: merging}` for one that
    waits on the home's merge, `{why: held, holder}` for one whose holder is named; for a line with no record, or one
    with no holder that waits on nothing, the first of `{why: no_team}` (no team of the repo is started),
    `{why: review}` (a record at a later stage of its team's flow, a review's, which the seat's one job never holds
    back and which runs on that stage's own model), `{why: cannot_run, words}` (`cannot`, read only here: the set's
    *cannot run board answers* words, or None), `{why: busy, holder}` (the seat's one running job session) and
    `{why: next}`. A holder is the graph's address: the home's own bare, a node's `id@<node>`."""

    def address(holder: str) -> str:
        sid, at, node = holder.partition("@")
        return sid if at and node == local else holder

    seat = {str(k): r for k, r in records.items() if r.get("seat") == "board-answers" and not r.get("closed_at")}
    said: list[str | None] = []
    running: list[str | None] = []  # the seat's one running job session, read once and only where a line needs it
    out: dict[str, dict[str, Any]] = {}
    for o in orders:
        oid = str(o.get("id") or "")
        if not oid.startswith(workorders.PREFIX):
            continue
        line = oid[len(workorders.PREFIX) :]
        r = seat.get(f"board-{line}") or {}
        if r.get("waits") in ("person", "merging"):
            out[line] = {"why": r["waits"]}
        elif r.get("holder"):
            out[line] = {"why": "held", "holder": address(str(r["holder"]))}
        elif not f.started:
            out[line] = {"why": "no_team"}
        elif _past_job_stage(r, f):
            out[line] = {"why": "review"}
        else:
            if not said:
                said.append(cannot())
            if not said[0] and not running:
                running.append(next((str(x["holder"]) for x in seat.values() if stage_job_pass.busy(x, f)), None))
            if said[0]:
                out[line] = {"why": "cannot_run", "words": said[0]}
            elif running[0]:
                out[line] = {"why": "busy", "holder": address(running[0])}
            else:
                out[line] = {"why": "next"}
    return out


def _past_job_stage(record: Mapping[str, Any], f: JobFacts) -> bool:
    """Whether `record` stands at a stage of its team's flow other than the job's own (a review's): its session is
    that stage's, never held back by the seat's one job nor run on the seat's model (`stage_job_pass.busy`)."""
    doc = f.docs.get(str(record.get("team")))
    return record.get("stage") is not None and doc is not None and record["stage"] != stage_job_start.job_stage(doc)


def run(
    store: StageStore,
    reach: JobReach,
    *,
    now: datetime,
    orders: Iterable[Mapping[str, Any]],
    pr_orders: Iterable[Mapping[str, Any]],
    boards: Mapping[str, Any] | None,
    rows: Iterable[Mapping[str, Any]],
    entries: Iterable[Mapping[str, Any]],
    sessions: SessionsRead,
    checkouts: Mapping[str, Collection[str]],
    local: str,
    started: Collection[str],
    docs: Mapping[str, Mapping[str, Any]],
    may_start: bool,
    gate_land: tuple[Gate, Land] | None = None,
    waits: list[dict[str, dict[str, Any]] | None] | None = None,
    cannot: Callable[[], str | None] = lambda: None,
    reread: Head | None = None,
) -> dict[str, tuple[JobStep, ...] | None]:
    """Both seats' passes, then the merges (`merges`, with `gate_land`). `entries` are the ledger's rows, for which
    pull requests are a pickable entry's work; `started` the repo's started teams and `docs` their flows. A seat whose
    records could not be read is None; with the stage records unread, neither seat's trigger can be told, so neither
    runs. `waits`, where given, gains once the passes are done what each open decided line's job waits on
    (`board_waits`, `cannot` its *cannot run* words), from the records as the passes left them, or None where they
    cannot be read: rule 13 then keeps its last reading, never an empty one."""
    rows = tuple(rows)
    orders, pr_orders = list(orders), list(pr_orders)
    try:
        with store.reading():  # the entries and the jobs over one tip (§4.9c *The records are read once*)
            records = {k: r for k, r in store.entries().items() if isinstance(r, Mapping)}
            jobs = {k: r for k, r in store.jobs().items() if isinstance(r, Mapping)}
            # an audit's filing pull request the home is still to merge by the gate is skipped until the gate ends
            filings = {n for a in store.audits().values() if (n := stage_audit.filing_merging(a)) is not None}
    except (StateError, ValueError):
        log.exception("the stage records could not be read for the jobs' triggers")
        return dict.fromkeys(stage_job.SEATS)
    held = held_read(rows, sessions, checkouts, local=local)
    first = min(started) if started else None
    pickable = [str(e.get("id")) for e in entries if first and pickable_on(dict(e), first)]
    work = stage_job.entries_work(pickable, records, rows, held=held or ())
    objects = {
        "board-answers": stage_job.board_objects(orders, records),
        "unheld-pull-requests": stage_job.pr_objects(
            pr_orders, records, jobs, work=work | filings, fixing=fixing(store, started, docs, rows)
        ),
    }
    if held is None:
        objects["unheld-pull-requests"] = {}  # a node not read may hold any pull request: none is nobody's this pass
    seen = stage_pass.addressed(sessions, local)  # a holder may be written in the home's `id@<local>` form
    f = JobFacts(
        now=now,
        live=stage_job_pass.live_keys(orders, rows),
        rows=rows,
        lines_open=lines_open(boards),
        sessions=seen.sessions,
        read_nodes=seen.read_nodes,
        open_asks=seen.open_asks,
        started=tuple(started),
        docs=docs,
        may_start=may_start,
    )
    out: dict[str, tuple[JobStep, ...] | None] = {}
    for seat in stage_job.SEATS:
        try:
            out[seat] = stage_job_pass.seat_pass(store, seat, objects[seat], f, reach)
        except Exception:  # noqa: BLE001 — one seat's failure is that seat's
            log.exception("the job pass of seat %s failed", seat)
            out[seat] = None
    if gate_land is not None:
        for seat, steps in merges(store, rows, docs, gate_land, reach, reread).items():
            if out.get(seat) is not None:
                out[seat] = (*(out[seat] or ()), *steps)
    if waits is not None:
        try:
            waits.append(board_waits(store.jobs(), orders, f, local=local, cannot=cannot))
        except (StateError, ValueError):
            log.exception("the job records could not be read for rule 13")
            waits.append(None)
    return out


def fixing(
    store: StageStore,
    started: Collection[str],
    docs: Mapping[str, Mapping[str, Any]],
    rows: Iterable[Mapping[str, Any]],
) -> frozenset[int]:
    """The open pull requests from the fix branch of an audit run that holds its lease (§4.9c *An audit may fix the
    docs itself*, TD-3039): the run's own until its end hands them on, which the trigger for pull requests nobody holds
    skips. A record not read names none."""
    branches: set[str] = set()
    for team in started:
        for a in (docs.get(team) or {}).get("audits") or []:
            if not isinstance(a, Mapping) or stage_audit.fixes_of(a) is None:
                continue
            key = flow3.key_of(a.get("name"))
            try:
                run = store.audit(team, key)
            except (StateError, ValueError):
                log.exception("the run record of audit %s/%s could not be read for its fix branch", team, key)
                continue
            if run and run.get("holder") and (b := stage_audit.fix_branch(team, key, run.get("started_at"))):
                branches.add(b)
    return frozenset(
        r["number"]
        for r in rows
        if r.get("state") == "open" and r.get("branch") in branches and isinstance(r.get("number"), int)
    )


MERGING = stage_job.JobAct("reconcile", "merging")


def merges(
    store: StageStore,
    rows: Iterable[Mapping[str, Any]],
    docs: Mapping[str, Mapping[str, Any]],
    gate_land: tuple[Gate, Land],
    reach: JobReach,
    reread: Head | None = None,
) -> dict[str, tuple[JobStep, ...]]:
    """Each job waiting `merging` has its merge made, by seat. Its head is its pull request's as `rows` read it (an
    open one's `head`), and its flow its team's (`docs`); a job whose team's flow is not read this pass is left as it
    is. One whose pull request `rows` read merged or closed is never gated again (TD-2579): it waits for Reconcile to
    read its object gone. A head `rows` read that is not the record's is read again (`reread`, TD-2772) before it
    refuses. One job's failure is that job's."""
    gate, land = gate_land
    rows = tuple(rows)
    heads = {r.get("number"): r.get("head") for r in rows if r.get("state") == "open"}
    shut = {r.get("number") for r in rows if r.get("state") in ("merged", "closed")}
    out: dict[str, list[JobStep]] = {}
    try:
        with store.reading():
            keys = stage_job_merge.merging(store)
            records = store.jobs()
    except (StateError, ValueError):
        log.exception("the job records could not be read for their merges")
        return {}
    for key in keys:
        record = records.get(key) or {}
        doc = docs.get(str(record.get("team") or ""))
        if doc is None:
            continue
        try:
            pr = record.get("pr")
            made = stage_job_merge.run(
                store, key, heads.get(pr), doc, gate, land, reach.line, shut=pr in shut, reread=reread
            )
        except Exception:  # noqa: BLE001 — one job's merge failing is that job's
            log.exception("the merge of job %s failed", key)
            continue
        out.setdefault(str(record.get("seat") or ""), []).append(JobStep(key, act=MERGING, made=made))
    return {seat: tuple(steps) for seat, steps in out.items()}
