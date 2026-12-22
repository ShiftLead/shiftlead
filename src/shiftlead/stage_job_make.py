"""The write of the one act the tick takes on a built-in seat's job (design §4.9d *How each one runs*, TD-2053).

`stage_job.choose` names the act; `make` writes it on the job's record under the store's lock, as `stage_make` writes an
entry's, after a fresh read still chooses it. What reaches the world — a session's start and its claim on the job's
work order, the home's plain board line and its close — is given as a `JobReach`, so one job's failure is that job's.
A session the write took the record from is named in `Made.end` for the caller to end. `stage_job_pass` calls it. An
offer on a record at a review stage starts that stage's session (the reach's `start` reads where the record stands),
told the reason of the move that brought the job there.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from shiftlead import stage_job, stage_job_end
from shiftlead.stage_end import Refused
from shiftlead.stage_job import JobAct, JobReading
from shiftlead.stage_job_start import lane_of
from shiftlead.stage_make import CREATE_MOVED, MOVED, Made, _came, pr_open
from shiftlead.stage_start import NoRoom, NotStarted, Nudge
from shiftlead.stagerecord import StageStore, StateMoved

LOST_TWICE = "two job sessions in a row were lost or went silent"
PR_CLOSED = "its pull request was closed unmerged, and its line is still decided"


@dataclass(frozen=True)
class JobReach:
    """How a job's act reaches the world. `start(record, came, freed=False)` starts the job's session, or the session
    of the review stage its record stands at, and returns its address, or None — `freed` where an offer again's end
    freed its live holder's place, so the pass's hold on a host that refused is not read (§4.9 *Room on a host*,
    TD-2512), and `NoRoom` raised where the start is held for room; `claim(holder, ref)` writes the holder's claim on
    the job's work order and returns why it was refused, or None; `line(record, reason)` adds the home's plain board
    line naming the seat, the object and the reason and returns its id, or None; `close_line(id)` closes that line;
    `end(holder)` ends a session and says whether it was live; `look(record)`, an offer's second look once its session
    is created, says what moved of the flow pick, the flow as read now and the team's copy of its flow, or None (§4.9c
    act 5); None reads none."""

    start: Callable[..., str | None]
    claim: Callable[[str, str], str | None]
    line: Callable[[Mapping[str, Any], str], str | None]
    close_line: Callable[[str], None]
    end: Callable[[str], Any]
    look: Callable[[Mapping[str, Any]], str | None] | None = None
    nudge: Nudge | None = None  # a line to a holder at rest (§4.9c act 4, TD-3459); None: none


def _offer(
    store: StageStore,
    record: dict[str, Any],
    act: JobAct,
    reach: JobReach,
    was: Mapping[str, Any] | None,
    freed: bool = False,
) -> Made:
    """Offer and Offer again: a fresh session (the seat's, or the review stage's the record stands at) holds the job,
    with its claim, and the record says so. Called with the repo's lock let go (§4.9c act 5): once the session is
    created and claimed, the lock is taken again and the record is written only where the job's record still has
    the content `was` the offer read (or is absent, as then) and the reach's second look finds nothing moved; else
    nothing is written and the session is named, with `moved`, for the caller to end. A session whose claim or record
    could not be written is named for the caller to end; the next pass offers afresh. A start held for room writes
    nothing and is marked `room`, its `offers` unchanged (§4.9 *Room on a host*, TD-2512)."""
    stage = record.get("stage")
    came = _came(record, str(stage))[0] if stage else None  # a job sent back by a review is told why
    try:
        holder = reach.start(record, came, freed=freed)
    except NoRoom as e:
        return Made(False, "held for room on its host", room=e.room)
    except NotStarted as e:  # the reason the note of a refusal that stands names (TD-2582)
        return Made(False, f"no session was started: {e}")
    except Exception as e:  # noqa: BLE001 — one job's failure is that job's
        return Made(False, f"the session could not be started: {e}")
    if holder is None:
        return Made(False, "no session was started")
    try:
        if refused := reach.claim(holder, lane_of(record)):
            return Made(False, f"the claim was refused: {refused}", end=holder)
        with store.locked():  # the second look (§4.9c act 5)
            if moved := _second_look(store.job(str(record["id"])) != was, reach.look, record):
                return Made(False, f"{CREATE_MOVED}: {moved}", end=holder, moved=True)
            store.put_job(stage_job.offered(record, holder, act), f"offered to {holder}")
    except StateMoved:  # no refusal: the started session is ended and the act chosen again (§4.9c)
        return Made(False, MOVED, end=holder, moved=True)
    except Exception as e:  # noqa: BLE001 — whatever failed, a started session must not be left unnamed
        return Made(False, f"the offer did not finish: {e}", end=holder)
    return Made(True)


def _second_look(
    record_moved: bool, look: Callable[[Mapping[str, Any]], str | None] | None, record: Mapping[str, Any]
) -> str | None:
    """What moved while a job's session was created: its record, else what the reach's look reads again."""
    if record_moved:
        return "its record moved"
    return look(record) if look is not None else None


def _to_person(store: StageStore, record: dict[str, Any], reason: str, reach: JobReach) -> Made:
    """The job waits on the person: the home's plain line written first, its id kept on the record."""
    try:
        line = reach.line(record, reason)
    except Exception as e:  # noqa: BLE001 — one job's failure is that job's; the next pass writes it
        return Made(False, f"the home's board line could not be written: {e}")
    if not line:
        return Made(False, "the home's board line could not be written")
    store.put_job(stage_job.to_person(record, line), f"to the person: {reason}")
    return Made(True)


def _gone(store: StageStore, record: dict[str, Any], reach: JobReach) -> Made:
    """The object is gone: the home's own line closed where the job waited on the person, then the record."""
    line = record.get("person_line")
    if record.get("waits") == "person" and line:
        try:
            reach.close_line(str(line))
        except Exception as e:  # noqa: BLE001 — the record stays open, so the next pass closes the line again
            return Made(False, f"the home's line could not be closed: {e}")
    store.put_job(stage_job.closed(record), "closed: its object is gone")
    return Made(True)


def _pass(store: StageStore, record: dict[str, Any], s: JobReading, doc: Mapping[str, Any], reach: JobReach) -> Made:
    """An `only-when` review stage with nothing to read counts as `ship` at its head, with no session (§4.9c)."""
    try:
        stage_job_end.pass_review(store, record, doc, s.head, reach.line)
    except Refused as e:  # nothing was written: the next pass tries again
        return Made(False, str(e))
    return Made(True)


def make(
    store: StageStore,
    key: str,
    act: JobAct,
    s: JobReading,
    reach: JobReach,
    *,
    seat: str,
    obj: str | int,
    team: str,
    opened_at: str,
    kind: str = "",
    reason: str = "",
    doc: Mapping[str, Any] | None = None,
) -> Made:
    """Write `act` on the job `key`, if a fresh read under the lock still chooses it. `seat`, `obj`, `team` and
    `opened_at` make the record of an object with none, or one whose record closed (a new job, written over it), and a
    pull request's `kind` and a sync's `reason` are kept on it (`stage_job.new_job`). An offer's session is created
    with the lock let go (§4.9c act 5); a silent holder is ended before it is, since a live session holds the name."""
    offering: tuple[dict[str, Any], Mapping[str, Any] | None, str | None] | None = None
    freed = False
    with store.locked():
        found = store.job(key)
        if stage_job.choose(found, s) != act:
            return Made(False, "the record moved since it was read")
        starts = act.name in ("offer", "offer-again") and act.case != "to-person"
        fresh = found is not None and not found.get("closed_at") and s.job_stage is not None
        if starts and fresh and act.review != (found.get("stage") not in (None, s.job_stage)):
            return Made(False, "the record moved since it was read")  # a review's session, or the seat's
        if found is None or found.get("closed_at"):
            record = stage_job.new_job(seat, obj, team, opened_at, kind=kind, reason=reason)
            if record["id"] != key:
                return Made(False, f"{seat} {obj} is not the job {key}")
        else:
            record = dict(found)
        held = record.get("holder")
        if act.name == "pass":
            got = _pass(store, record, s, doc or {}, reach)
        elif act.name == "offer":
            offering = (record, deepcopy(found), held)
        elif act.name == "offer-again" and act.case == "to-person":
            pr = stage_job.open_pr(record, s)  # the work is not lost (§4.9c *A second loss names the pull request*)
            got = _to_person(store, record, f"{LOST_TWICE}. {pr_open(pr)[:-1]}" if pr else LOST_TWICE, reach)
        elif act.name == "offer-again":
            try:  # a silent holder may still run: it is ended before another takes the job (§4.9d)
                freed = bool(reach.end(str(held)))  # a live holder's place is the replacement's (TD-2512)
            except Exception as e:  # noqa: BLE001 — nothing is started beside it; the next pass tries again
                return Made(False, f"the silent session could not be ended: {e}")
            offering = ({**record, "holder": None}, deepcopy(found), None)  # the old holder is ended already
        elif act.case == "object-gone":
            got = _gone(store, record, reach)
        elif act.case == "pr-closed":
            got = _to_person(store, record, PR_CLOSED, reach)
        elif act.case == "person-cleared":
            store.put_job(stage_job.cleared(record), "the person closed the home's line: offered afresh")
            got = Made(True)
        elif act.case == "stage-gone":
            moved = {**stage_job.moved(record, str(record["team"])), "holder": None}  # its holder ended first
            store.put_job(moved, "its stage left the flow: offered afresh")
            got = Made(True)
        elif act.case == "team-moved" and s.first_started:
            store.put_job(stage_job.moved(record, s.first_started), f"given to team {s.first_started}")
            got = Made(True)
        else:
            return Made(False, f"{act.name} {act.case} is no job's act")
        if offering is None:
            if got.made and held and got.end is None:
                return Made(True, got.why, end=str(held))  # the session the act took the record from
            return got
    # the lock is let go while the session is created (§4.9c act 5)
    record, was, held = offering
    got = _offer(store, record, act, reach, was, freed)
    if got.made and held and got.end is None:
        return Made(True, got.why, end=str(held))
    return got
