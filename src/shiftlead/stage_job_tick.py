"""The two built-in seats' passes over their jobs as the tick takes them (design §4.9d *How each one runs*, TD-2053).

`run` is called by `stage_tick.run` after the repo's teams' pass, with the parts of the home's repo reading the jobs
read: its work orders (the board's open decided lines, a moved repo's answered entries),
its pull request orders, its boards and its pull request rows.
It makes each seat's trigger (`stage_job.board_objects`, `pr_objects`), one `JobFacts`, and takes
`stage_job_pass.seat_pass` for each seat. `reach_for` is how a job's act reaches the world: its session launched by
`stage_job_start.launch` on the seat's model (`builtinstore`, the set the repo uses) and created through the host
agent, and its claim on the job's work order.

Once both seats have passed, each job that waits `merging` has its merge made (`stage_job_merge.run`), with the
repo's one gate and land the teams' pass keeps.

A job is offered only while a team of the repo is started (`stage_start.team_started`, the home's started mark,
TD-2065), and no team is marked before the cut-over.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from sessionorc import builtinstore, workorders
from sessionorc import settings as settings_mod
from shiftlead import (
    flow3,
    stage_audit,
    stage_explain,
    stage_job,
    stage_job_merge,
    stage_job_pass,
    stage_job_start,
    stage_pass,
    stage_size,
    stage_start,
)
from shiftlead import org as orgmod
from shiftlead.stage_fetch import SessionsRead, by_entry, held_read, row_of
from shiftlead.stage_job_make import JobReach
from shiftlead.stage_job_pass import JobFacts, JobStep
from shiftlead.stage_merge import Gate, Head, Land
from shiftlead.stage_read import pickable_on
from shiftlead.stage_work import RowIndex
from shiftlead.stagerecord import StageStore, StateError
from shiftlead.statebranch import NOWHERE, Elsewhere

log = logging.getLogger(__name__)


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

    return JobReach(
        start=start,
        claim=lambda holder, ref: stage_start.claim(call, holder, ref),
        end=lambda holder: stage_start.end(call, holder, "its job record no longer names it", ask=True),
        look=_look_of(looks) if looks is not None else None,
        nudge=lambda holder, rest, line: stage_start.nudge(call, holder, rest, line),
    )


def _look_of(looks: Mapping[str, Callable[[], str | None]]) -> Callable[[Mapping[str, Any]], str | None]:
    """A job's second look, by its record's team (§4.9c act 5)."""

    def look(record: Mapping[str, Any]) -> str | None:
        team = str(record.get("team") or "")
        got = looks.get(team)
        return got() if got is not None else f"team {team}'s flow was not read this pass"

    return look


def _drop_held_elsewhere(
    objects: Mapping[str, dict[str, Any]],
    jobs: Mapping[str, Mapping[str, Any]],
    rows: Iterable[Mapping[str, Any]],
    there: Elsewhere,
    repo: str,
) -> None:
    """The objects with no open job here that another home's live session holds taken out of the seats' triggers
    (§4.4c *A claim no team made*): a decided line or an answered entry claimed there, and a pull request claimed there
    or on a branch a session there stands on. A job open here goes on."""
    by_number = {r.get("number"): r for r in rows}
    opened = {k for k, r in jobs.items() if not r.get("closed_at")}
    for seat, got in objects.items():
        for key in [k for k in got if k not in opened]:
            if seat == "board-answers":
                held = there.claimed(_line_ref(key), repo)
            else:
                n = int(key.removeprefix("pr-"))
                held = there.holds_pr(by_number.get(n) or {"number": n}, repo)
            if held:
                del got[key]


def _line_ref(key: str) -> str:
    """The reference a board-answers job's session claims, from the job's key (`stage_job.order_key`)."""
    if key.startswith("answer-"):
        return key.removeprefix("answer-")
    return f"{workorders.PREFIX}{key.removeprefix('board-')}"


Begins = Callable[..., bool]  # `homes.begins_here` with this home and its reading bound: `(team=, takes=, mine_pr=)`


def pr_teams(
    entries: Iterable[Mapping[str, Any]],
    records: Mapping[str, Mapping[str, Any]],
    rows: Iterable[Mapping[str, Any]] | RowIndex,
    repo: str,
) -> dict[int, tuple[str, bool]]:
    """Each open pull request that is the work of an entry naming a team, with that team and whether a session of it
    could take the entry now (§4.4c *Stuck work another home has*, 4). An entry with an open record is read by it."""
    named = {str(e.get("id")): dict(e) for e in entries if e.get("team")}
    takes = {tid for tid, e in named.items() if pickable_on(e, str(e["team"]))}
    got = stage_job.entry_prs(named, records, rows, repo=repo)
    return {n: (str(named[tid]["team"]), tid in takes) for n, tid in got.items()}


def begins_pr(n: int, begins: Begins, teams: Mapping[int, tuple[str, bool]], rows: Iterable[Mapping[str, Any]]) -> bool:
    """Whether this home would begin work on pull request `n`, which no record carries and nobody holds."""
    team, takes = teams.get(n, ("", False))
    outside = next((r.get("outside") for r in rows if r.get("number") == n), None)
    return begins(team=team, takes=takes, mine_pr=not outside)


def board_waits(  # noqa: C901 — TD-3724
    records: Mapping[str, Mapping[str, Any]],
    orders: Iterable[Mapping[str, Any]],
    f: JobFacts,
    *,
    local: str,
    cannot: Callable[[], str | None],
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    there: Elsewhere | None = None,
    repo: str = "",
    begins: Begins | None = None,
) -> dict[str, dict[str, Any]]:
    """What each work order's job waits on, for rule 13 (design §4.9e *Rule 13*, TD-2539), by the decided line's eight
    hex digits, or by the `TD-n` of a moved repo's answered entry (§4.4b): `{why: person}` for a record that
    waits on the person (not reported), `{why: merging}` for one that
    waits on the home's merge, `{why: held, holder}` for one whose holder is named; for a line with no record, or one
    with no holder that waits on nothing, the first of `{why: no_team}` (no team of the repo is started),
    `{why: review}` (a record at a later stage of its team's flow, a review's, which the seat's one job never holds
    back and which runs on that stage's own model), `{why: cannot_run, words}` (`cannot`, read only here: the set's
    *cannot run board answers* words, or None), `{why: busy, holder}` (the seat's one running job session) and
    `{why: next}`. A holder is the graph's address: the home's own bare, a node's `id@<node>`. A line whose job is
    another listed home's team's is `{why: elsewhere}` (§4.4c *Stuck work another home has*, 1). So is, with
    `unheld: true`, one that no record of a team carries and another home's claim holds (3), and one with no job that
    this home would not begin (`begins`, 4): a session here that holds the line has it read here all the same (2),
    which the reader of this knows and these records do not."""

    seat = {str(k): r for k, r in records.items() if r.get("seat") == "board-answers" and not r.get("closed_at")}
    said: list[str | None] = []
    running: list[str | None] = []  # the seat's one running job session, read once and only where a line needs it
    out: dict[str, dict[str, Any]] = {}
    for o in orders:
        oid = str(o.get("id") or "")
        if (key := stage_job.order_key(o)) is None:
            continue
        line = oid.removeprefix(workorders.PREFIX)
        r = seat.get(key) or {}
        if r and elsewhere(r.get("team")):
            # a job naming no team is read as work no record carries: a session here holding it comes first
            out[line] = {"why": "elsewhere", **({} if r.get("team") else {"unheld": True})}
        elif (not r.get("team") and there and there.claimed(_line_ref(key), repo)) or (
            not r and begins is not None and not begins(mine_pr=False)  # a line is the shared-work home's alone
        ):
            out[line] = {"why": "elsewhere", "unheld": True}
        elif r.get("waits") in ("person", "merging"):
            out[line] = {"why": r["waits"]}
        elif r.get("holder"):
            out[line] = {"why": "held", "holder": _address(str(r["holder"]), local)}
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
                out[line] = {"why": "busy", "holder": _address(running[0], local)}
            else:
                out[line] = {"why": "next"}
    return out


PR_SEAT = "unheld-pull-requests"


def pr_waits(  # noqa: C901 — TD-3724
    records: Mapping[str, Mapping[str, Any]],
    jobs: Mapping[str, Mapping[str, Any]],
    audits: Mapping[tuple[str, str], Mapping[str, Any]],
    f: JobFacts,
    *,
    entries: Iterable[Mapping[str, Any]] = (),
    person: str = "",
    orders: Iterable[Mapping[str, Any]] = (),
    limits: Mapping[str, stage_size.Limits] | None = None,
    held: Iterable[Mapping[str, Any]] = (),
    local: str,
    cannot: Callable[[], str | None],
    team_cannot: Callable[[str], str | None],
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    repo: str = "",
    begins: Begins | None = None,
    held_prs: Collection[int] = (),
    logins: Collection[str] = (),
    given: Callable[..., str] | None = None,
    gone: Callable[[str | None], bool] = lambda _team: False,
) -> dict[str, dict[str, Any]]:
    """What each open pull request's work waits on, for rule 13 after the cut-over (design §6 rule 13 *An open pull
    request, after the cut-over*, TD-3152), by its number as text. Read once every sweep of the pass is done: `records`,
    `jobs` and `audits` are the store's as the pass left them, `held` the starts it held for room (`RepoPass.held`).

    **Carried** (`by` is `stage`, `job` or `audit`, with the carrying record's own instants as `at`): the first of an
    open stage record whose `pr` it is (with its `entry` and `stage`), the seat for pull requests nobody holds' open
    job for it (a `carry` job's by its own pull request), and an
    audit's run (its filing while the home's gate on it runs, or its fix branch's while it has a
    holder). `why` is `person`, `held` (with `holder` and the `ref` it claimed), `merging`, `parts`, or what keeps its
    next session from starting: for a stage record `stopped` (with `team`), `cannot_run` (`team_cannot`'s words),
    `room`, `queued` (with the `holders` it waits behind) or `next`; for a job `_seat_wait`'s. Ahead of `stopped`, a
    stage record with no holder whose entry waits for a date, an event or a decision reads `gate`, with
    `workorders.gate_wait`'s `on` and, as `words`, its why; one behind an entry that still blocks it and its
    `answer_over` does not hold reads `gate` with `on: entry` (§4.9c *An entry that waits is offered no session*):
    `entries` are the repo reading's and `person` the repo's.

    **Not carried** (no `by`): a pickable entry's work reads `room`, `queued` or `next` at the stage a new entry of its
    kind starts in, with the entry as `offer`; else the seat's order (`orders`) reads the seat's reasons. One that is
    neither is left out. `{why: board}` is one a board answers' job carries, which rule 13 reads by its line.

    One no record carries, no session here holds (`held_prs`) and this home would not begin (`begins`) is
    `{why: elsewhere}` (§4.4c *Stuck work another home has*, 4). So is a stranger's pull request, one whose author is
    no listed home's account (`logins`), with `stranger: true`: its *Inbox row: another login's PR* is drawn on no
    other home than the one this order gives it to, a carried one's included, and `on` names that home (`given`,
    `homes.given_to` bound), where a hand-over is to be pressed.

    `cannot` is the seat's set's *cannot run* words and `team_cannot` a team's, each asked once and only where needed.
    A holder is the graph's address, as `board_waits` gives it."""
    entries, held, limits = [dict(e) for e in entries], list(held), limits or {}
    opened = {str(k): r for k, r in sorted(records.items()) if not r.get("closed_at")}
    kinds = {str(e.get("id")): str(e.get("kind") or "") for e in entries}
    places = _Places(opened, audits, f.docs, limits, held, kinds, local)
    refused = {str(h.get("ref")) for h in held}
    rows_by_entry = by_entry(entries)
    said: dict[str, str | None] = {}

    def team_words(team: str) -> str | None:
        if team not in said:
            said[team] = team_cannot(team)
        return said[team]

    seat = _Seat(jobs, f, refused, local, cannot)
    out: dict[str, dict[str, Any]] = {}
    carriers: dict[str, str] = {}  # each pull request another home's record carries, with the record's team
    for r in jobs.values():
        if r.get("closed_at"):
            continue
        if elsewhere(r.get("team")):
            # a job of the seat for pull requests nobody holds names its pull request as its object, having none yet
            for num in (r.get("pr"), r.get("object") if r.get("seat") == PR_SEAT else None):
                if (n := _number(num)) is not None and (r.get("team") or n not in held_prs):
                    out[str(n)] = {"why": "elsewhere"}
                    carriers[str(n)] = str(r.get("team") or "")
            continue
        if _number(r.get("pr")) is None:
            continue
        if r.get("seat") == "board-answers":
            out[str(r["pr"])] = {"why": "board"}
        elif r.get("kind") == stage_job.CARRY and (n := _number(r.get("object"))) is not None:
            # its own pull request, held as a board answer's is: the work order is still its closed object's
            out[str(r["pr"])] = {"by": "job", "at": _instants(r), **seat.wait(n, r)}
    for tid, r in opened.items():
        if elsewhere(r.get("team")):  # the pull request it names, or the one reconcile would write on it
            for num in stage_job.carried_prs([r], f.rows):
                out.setdefault(str(num), {"why": "elsewhere"})
                carriers.setdefault(str(num), str(r.get("team") or ""))
            continue
        n = _number(r.get("pr"))
        if n is None or str(n) in out:
            continue
        team, stage = str(r.get("team") or ""), str(r.get("stage") or "")
        got: dict[str, Any] = {"by": "stage", "entry": tid, "stage": stage, "at": _instants(r)}
        if r.get("waits") == "person":
            got["why"] = "person"
        elif r.get("holder"):
            got.update(why="held", holder=_address(str(r["holder"]), local), ref=tid)
        elif r.get("waits") in ("merging", "parts"):
            got["why"] = r["waits"]
        elif (row := row_of(rows_by_entry, tid)) and (gate := workorders.gate_wait(row, person, f.now.date())):
            got.update(why="gate", on=gate["on"], words=gate["why"])
        elif row and (behind := [b for b in workorders.blocked_behind(row) if b not in (r.get("answer_over") or ())]):
            got.update(why="gate", on="entry", words=f"{tid} waits for {', '.join(behind)}")
        elif team not in f.started:
            got.update(why="stopped", team=team)
        elif words := team_words(team):
            got.update(why="cannot_run", words=words)
        elif tid in refused:
            got["why"] = "room"
        else:
            got.update(places.wait(team, stage) or {"why": "next"})
        out[str(n)] = got
    for r in seat.jobs.values():
        n = _number(r.get("object"))
        if n is not None and str(n) not in out and r.get("kind") != stage_job.CARRY:  # its object is closed
            out[str(n)] = {"by": "job", "at": _instants(r), **seat.wait(n, r)}
    for (team, name), run in sorted(audits.items()):
        at = [run.get("started_at")]
        # a gone team's filing is read as any pull request is (§4.4c *A home that is gone*)
        n = None if gone(team) else stage_audit.filing_merging(run)
        if elsewhere(team):  # its filing and its fix branch's, whoever holds the run or nobody
            branch = stage_audit.fix_branch(team, name, run.get("started_at"))
            fixes = [r["number"] for r in f.rows if branch and r.get("state") == "open" and r.get("branch") == branch]
            for num in (n, *fixes):
                if num is not None:
                    out.setdefault(str(num), {"why": "elsewhere"})
                    carriers.setdefault(str(num), str(team or ""))
            continue
        if n is not None and str(n) not in out:
            since = (run.get(stage_audit.FILING_MERGE) or {}).get("since")
            out[str(n)] = {"by": "audit", "why": "merging", "at": [str(x) for x in (*at, since) if x]}
        branch = stage_audit.fix_branch(team, name, run.get("started_at")) if run.get("holder") else None
        for row in f.rows if branch else ():
            if row.get("state") == "open" and row.get("branch") == branch and str(row.get("number")) not in out:
                out[str(row["number"])] = {
                    "by": "audit",
                    "why": "held",
                    "holder": _address(str(run["holder"]), local),
                    "ref": stage_audit.lease_ref(team, name),
                    "at": [str(x) for x in at if x],
                }
    first = f.first_started
    pickable = [str(e.get("id")) for e in entries if first and pickable_on(dict(e), first)]
    for n, tid in stage_job.entry_prs(pickable, records, f.index, repo=repo).items():
        if str(n) not in out and first:
            key = stage_pass.way_in(f.docs.get(first), kinds.get(tid) == "design-first")
            wait = {"why": "room"} if tid in refused else places.wait(first, key)
            out[str(n)] = {"offer": tid, **(wait or {"why": "next"})}
    for key in stage_job.pr_objects(orders, records, jobs):
        n = key.removeprefix("pr-")
        if n not in out:
            out[n] = seat.wait(int(n), {})
    if begins is None:
        return out
    teams = pr_teams(entries, records, f.index, repo)
    theirs = {str(login).casefold() for login in logins}
    carried = {n for n, got in out.items() if "by" in got or got.get("why") in ("board", "elsewhere")}
    for row in f.rows:
        number = _number(row.get("number"))
        if number is None or row.get("state") != "open":
            continue
        stranger = bool(row.get("outside")) and str(row.get("author") or "").casefold() not in theirs
        team, takes = teams.get(number, ("", False))
        if (by := carriers.get(str(number))) is not None and out.get(str(number)) == {"why": "elsewhere"}:
            if stranger:  # its row is the record's home's (§4.4c *A collaborator's pull request*)
                on = given(team=by, carried=True) if given else ""
                out[str(number)] = {"why": "elsewhere", "stranger": True, "on": on}
            continue
        if str(number) in carried or number in held_prs:
            continue
        # a stranger's is read by the home that would begin it, whatever account the homes are on
        here = begins(team=team, takes=takes, mine_pr=False) if stranger else begins_pr(number, begins, teams, f.rows)
        if not here:
            got = {"why": "elsewhere"}
            if stranger:
                got |= {"stranger": True, "on": given(team=team, takes=takes) if given else ""}
            out[str(number)] = got
    return out


def _number(value: Any) -> int | None:
    try:
        return None if isinstance(value, bool) else int(value)
    except (TypeError, ValueError):
        return None


def _address(holder: str, local: str) -> str:
    """A record's holder as the graph's address: the home's own bare, a node's `id@<node>`."""
    sid, at, node = holder.partition("@")
    return sid if at and node == local else holder


def _instants(record: Mapping[str, Any]) -> list[str]:
    """A stage or job record's own instants: its `entered_at` and its newest `history` row's `at`."""
    rows = [str(h["at"]) for h in record.get("history") or () if isinstance(h, Mapping) and h.get("at")]
    return [str(x) for x in (record.get("entered_at"), rows[-1] if rows else None) if x]


class _Places:
    """What holds each team's places (§6 rule 13 *It waits for a place*): its `stage_size.Room` as the pass left the
    records, the same with the pass's starts held for room taken, and the sessions of it by what each holds."""

    def __init__(  # noqa: C901 — TD-3724
        self,
        records: Mapping[str, Mapping[str, Any]],
        audits: Mapping[tuple[str, str], Mapping[str, Any]],
        docs: Mapping[str, Mapping[str, Any]],
        limits: Mapping[str, stage_size.Limits],
        held: Iterable[Mapping[str, Any]],
        kinds: Mapping[str, str],
        local: str,
    ) -> None:
        self.live: dict[str, stage_size.Room] = {}
        self.taken: dict[str, stage_size.Room] = {}
        self.stages: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.audits: dict[str, list[dict[str, Any]]] = {}
        for tid, r in records.items():
            if r.get("holder"):
                who = {"holder": _address(str(r["holder"]), local), "entry": tid}
                if (n := _number(r.get("pr"))) is not None:
                    who["pr"] = n
                self.stages.setdefault((str(r.get("team")), str(r.get("stage"))), []).append(who)
        for team, doc in docs.items():
            named = {flow3.key_of(a.get("name")) for a in doc.get("audits") or () if isinstance(a, Mapping)}
            for (t, name), run in sorted(audits.items()):
                if t == team and name in named and run.get("holder"):
                    who = {"holder": _address(str(run["holder"]), local), "ref": stage_audit.lease_ref(t, name)}
                    self.audits.setdefault(team, []).append(who)
        for team, numbers in limits.items():
            counted = stage_size.stage_held(records, team)
            n = len(self.audits.get(team, ()))
            self.live[team] = stage_size.Room(numbers, counted, n)
            self.taken[team] = stage_size.Room(numbers, counted.copy(), n)
        for h in held:
            kind, _, team = str(h.get("scope") or "").partition(":")
            room, tid = self.taken.get(team), str(h.get("ref"))
            if room is not None and kind == "audits":
                room.take_audit()
            elif room is not None and kind == "team":
                at = (records.get(tid) or {}).get("stage") or stage_pass.way_in(
                    docs.get(team), kinds.get(tid) == "design-first"
                )
                if at:
                    room.take_stage(str(at))

    def wait(self, team: str, stage: str | None) -> dict[str, Any] | None:
        """What the place a start of `team` at `stage` needs is held by: `{why: queued, holders}` where its stage is at
        its number, else the team at its `most`, by running sessions; `{why: room}` where a start held for room has it;
        None where it is free."""
        live, taken = self.live.get(team), self.taken.get(team)
        if live is None or taken is None or not stage:
            return None
        if live.stage_full(stage):
            return _queued(self.stages.get((team, stage), ()))
        if taken.stage_full(stage):
            return {"why": "room"}
        if live.team_full():
            mine = [w for (t, _), ws in self.stages.items() if t == team for w in ws]
            return _queued([*mine, *self.audits.get(team, ())])
        return {"why": "room"} if taken.team_full() else None


def _queued(holders: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    return {"why": "queued", "holders": sorted((dict(h) for h in holders), key=lambda h: str(h["holder"]))}


class _Seat:
    """The seat for pull requests nobody holds, as rule 13 reads a pull request of its: `board_waits`' reasons over its
    records, with a start held for room before the one running job, which is `queued` behind that session."""

    def __init__(
        self,
        jobs: Mapping[str, Mapping[str, Any]],
        f: JobFacts,
        refused: Collection[str],
        local: str,
        cannot: Callable[[], str | None],
    ) -> None:
        self.jobs = {str(k): r for k, r in sorted(jobs.items()) if r.get("seat") == PR_SEAT and not r.get("closed_at")}
        self.f, self.local, self.cannot = f, local, cannot
        self.refused = {r.removeprefix(f"job:{PR_SEAT}/") for r in refused if r.startswith(f"job:{PR_SEAT}/")}
        self.said: list[str | None] = []

    def wait(self, n: int, r: Mapping[str, Any]) -> dict[str, Any]:
        """What pull request `n`, its job `r` or none yet, waits on."""
        if r.get("waits") in ("person", "merging"):
            return {"why": r["waits"]}
        if r.get("holder"):
            return {
                "why": "held",
                "holder": _address(str(r["holder"]), self.local),
                "ref": f"{workorders.PR_PREFIX}{n}",
            }
        if not self.f.started:
            return {"why": "no_team"}
        if f"pr-{n}" in self.refused:
            return {"why": "room"}
        if _past_job_stage(r, self.f):
            return {"why": "review"}
        if not self.said:
            self.said.append(self.cannot())
        if self.said[0]:
            return {"why": "cannot_run", "words": self.said[0]}
        if any(not _past_job_stage(self.jobs.get(k) or {}, self.f) for k in self.refused):
            return {"why": "room"}  # the seat's one place is a start's that is held for room
        running = [
            {"holder": _address(str(x["holder"]), self.local), "pr": _number(x.get("object"))}
            for x in self.jobs.values()
            if self._running(x)
        ]
        return _queued(running) if running else {"why": "next", "seat": PR_SEAT}

    def _running(self, r: Mapping[str, Any]) -> bool:
        """Whether a record holds the seat's one place: `stage_job_pass.busy`, or a holder this pass started, which the
        pass's own reading of the sessions, taken before it, does not have."""
        if not r.get("holder") or r.get("waits") or _past_job_stage(r, self.f):
            return False
        return stage_job_pass.busy(r, self.f) or str(r["holder"]) not in self.f.sessions


def _past_job_stage(record: Mapping[str, Any], f: JobFacts) -> bool:
    """Whether `record` stands at a stage of its team's flow other than the job's own (a review's): its session is
    that stage's, never held back by the seat's one job nor run on the seat's model (`stage_job_pass.busy`)."""
    doc = f.docs.get(str(record.get("team")))
    return record.get("stage") is not None and doc is not None and record["stage"] != stage_job_start.job_stage(doc)


def run(  # noqa: C901 — TD-3724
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
    root: Path | str | None = None,
    protected: Collection[str] | None = None,
    disk_full: Mapping[str, list[dict[str, Any]]] | None = None,
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    there: Elsewhere | None = None,
    ours: Callable[[], bool] | None = None,
    begins: Begins | None = None,
    begun: Callable[[int], str | None] = lambda _number: None,
    gone: Callable[[str | None], bool] = lambda _team: False,
    text_of: Callable[[str], str | None] | None = None,
) -> dict[str, tuple[JobStep, ...] | None]:
    """Both seats' passes and the explainer's (`text_of`, an open entry's text at the default branch; none given, it
    does not run), then the merges (`merges`, with `gate_land`). `entries` are the ledger's rows, for which
    pull requests are a pickable entry's work; `started` the repo's started teams and `docs` their flows. A seat whose
    records could not be read is None; with the stage records unread, neither seat's trigger can be told, so neither
    runs. `waits`, where given, gains once the passes are done what each open decided line's job waits on
    (`board_waits`, `cannot` its *cannot run* words), from the records as the passes left them, or None where they
    cannot be read: rule 13 then keeps its last reading, never an empty one."""
    rows = tuple(rows)
    orders, pr_orders = list(orders), list(pr_orders)
    try:
        with store.reading():  # the entries and the jobs over one tip (§4.9c *The records are read once*)
            records = {k: r for k, r in store.seen().items() if isinstance(r, Mapping)}
            jobs = {k: r for k, r in store.seen_jobs().items() if isinstance(r, Mapping)}
            # an audit's filing pull request the home is still to merge by the gate is skipped until the gate ends
            # one of a team no home lists holds nothing back: nobody will merge it (§4.4c *A home that is gone*)
            filings = {
                n
                for (team, _), a in store.audits().items()
                if not gone(team) and (n := stage_audit.filing_merging(a)) is not None
            }
    except (StateError, ValueError):
        log.exception("the stage records could not be read for the jobs' triggers")
        return dict.fromkeys(stage_job.SEATS)
    there = there or NOWHERE
    repo = Path(root).name if root else ""
    held = held_read(rows, sessions, checkouts, local=local, there=there, repo=repo)
    first = min(started) if started else None
    pickable = [str(e.get("id")) for e in entries if first and pickable_on(dict(e), first)]
    index = RowIndex(rows)  # once, for every walk of the pass over all the entries
    work = stage_job.entries_work(pickable, records, index, held=held or (), repo=repo)
    objects = {
        "board-answers": stage_job.board_objects(orders, records),
        "unheld-pull-requests": stage_job.pr_objects(
            pr_orders, records, jobs, work=work | filings, fixing=fixing(store, started, docs, rows)
        ),
    }
    if held is None:
        objects["unheld-pull-requests"] = {}  # a node not read may hold any pull request: none is nobody's this pass
    _drop_held_elsewhere(objects, jobs, rows, there, repo)
    seen = stage_pass.addressed(sessions, local)  # a holder may be written in the home's `id@<local>` form
    for n in stage_job.carried_prs((r for r in records.values() if elsewhere(r.get("team"))), rows):
        objects["unheld-pull-requests"].pop(f"pr-{n}", None)  # another home's record's pull request, named or not yet
    repo = Path(root).name if root else ""
    if begins is not None:  # a job is offered for none another home would begin (§4.4c *Stuck work*, 4)
        teams = pr_teams(entries, records, index, repo)
        for key in list(objects["unheld-pull-requests"]):
            if not begins_pr(int(key.removeprefix("pr-")), begins, teams, rows):
                objects["unheld-pull-requests"].pop(key)
    if ours is not None and not ours():  # no new job but by the shared-work home (§4.4c); an open one is its team's
        kept = {k for k, r in jobs.items() if not r.get("closed_at") and r.get("team")}
        objects = {seat: {k: o for k, o in got.items() if k in kept} for seat, got in objects.items()}
    f = JobFacts(
        now=now,
        live=stage_job_pass.live_keys(orders, rows, jobs),
        rows=rows,
        sessions=seen.sessions,
        read_nodes=seen.read_nodes,
        open_asks=seen.open_asks,
        started=tuple(started),
        docs=docs,
        may_start=may_start,
        root=root,
        protected=protected,
        disk_full=disk_full,
    )
    out: dict[str, tuple[JobStep, ...] | None] = {}
    for seat in stage_job.SEATS:
        try:
            out[seat] = stage_job_pass.seat_pass(store, seat, objects[seat], f, reach, elsewhere, ours)
        except Exception:  # noqa: BLE001 — one seat's failure is that seat's
            log.exception("the job pass of seat %s failed", seat)
            out[seat] = None
    if text_of is not None:  # the explainer's questions and jobs (§4.9i, TD-4167)
        try:
            entries = list(entries)
            questions = stage_explain.read_questions(entries, records, text_of, orders=orders, now=now)
            out[stage_explain.SEAT] = stage_explain.seat_pass(
                store,
                questions,
                f,
                reach,
                entries=entries,
                text_of=text_of,
                items=stage_explain.items_of(boards),
                elsewhere=elsewhere,
                ours=ours,
            )
        except Exception:  # noqa: BLE001 — one seat's failure is that seat's
            log.exception("the job pass of seat %s failed", stage_explain.SEAT)
            out[stage_explain.SEAT] = None
    if gate_land is not None:
        for seat, steps in merges(store, rows, docs, gate_land, reach, reread, elsewhere, begun).items():
            if out.get(seat) is not None:
                out[seat] = (*(out[seat] or ()), *steps)
    if waits is not None:
        try:
            waits.append(
                board_waits(
                    store.seen_jobs(),
                    orders,
                    f,
                    local=local,
                    cannot=cannot,
                    elsewhere=elsewhere,
                    there=there,
                    repo=repo,
                    begins=begins,
                )
            )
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
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    begun: Callable[[int], str | None] = lambda _number: None,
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
            records = store.seen_jobs()
    except (StateError, ValueError):
        log.exception("the job records could not be read for their merges")
        return {}
    for key in keys:
        record = records.get(key) or {}
        doc = docs.get(str(record.get("team") or ""))
        if doc is None or elsewhere(record.get("team")):
            continue
        try:
            pr = record.get("pr")
            made = stage_job_merge.run(
                store, key, heads.get(pr), doc, gate, land, shut=pr in shut, reread=reread, begun=begun
            )
        except Exception:  # noqa: BLE001 — one job's merge failing is that job's
            log.exception("the merge of job %s failed", key)
            continue
        out.setdefault(str(record.get("seat") or ""), []).append(JobStep(key, act=MERGING, made=made))
    return {seat: tuple(steps) for seat, steps in out.items()}
