"""An audit's run record: its clock, its lease and its outcomes (design §4.9c, act 6, TD-2053).

An audit is no stage and takes no entry. Its file on the state branch (`StageStore.audit`, `audits/<team>/<name>.json`)
carries its last run: `started_at`, the `holder` whose claim is the run's lease, the `base` commit that was the default
branch's head when it started, `offers`, and `ended` (`{outcome, reason, at}`) once the run is over: its session's
outcome, one of `OUTCOMES`, or `lost` for a run rested at its second loss.

This module is pure, as `stage_acts` is: `choose` names the one act a pass takes on an audit, and `started`, `again`,
`rested` and `finished` are the record each writes; `next_round` is when the audit next comes round, as the team page
draws it. It reads nothing and writes nothing. An audit with no run record yet (its team's first start,
or an audit just added) is due at once, so its first run sets the commit its count runs from. A run's lease is its
holder's claim on `lease_ref`, renewed by claiming again (§4.9c, act 5) and read as lapsed as an entry's claim
is (act 4).

A run lost or silent is offered again once, as an entry's holder is (act 4); lost again, the audit **rests**: the run
ends as `lost`, its clock runs afresh from the second loss (so a `merged-pull-requests` count already past its number
does not start it at once), and the caller tells the person once. A run whose session's start never took
(`Holder.never_took`), lost, silent or stuck, is offered again once spending no offer (case `never-took`), as an
entry's holder is (act 4, TD-2910): `again` marks the run `never_took: true`, so the next such start of the run counts;
a fresh run (`started`) carries no mark. A run whose holder the machine ended (`Holder.killed`) is offered again
the same way, once a run, its case `killed`: `again` marks it `killed: true`, and the next kill of the run counts
(§4.9c act 4 *A kill counts no offer, once a stage*, TD-2819). One a full temporary disk stopped (`Holder.full_disk`)
likewise, its case `full-disk` and the run marked `full_disk: true` (TD-3461).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sessionorc.instants import instant
from shiftlead.flow3 import EVERY, NEVER
from shiftlead.stage_acts import FULL_DISK, KILLED, NEVER_TOOK, SECOND_LOSS, Holder

OUTCOMES = ("findings-filed", "nothing-found", "other")
READ = ("findings-filed", "nothing-found")  # the ends whose run read its range: `read_from` moves to the run's base
ENDS_KEPT = 2  # a `list:` audit's newest accepted ends its record keeps (§4.9c, TD-3645)
MEASURING = ("queued", "running")  # a run being measured (§4.9c *Coverage*, TD-3040): its record holds the audit
FILING_MERGE = "filing_merge"  # a filing pull request the home is to merge by the gate: `{since}` (TD-3038)
FILING_GATE = "filing_gate"  # how that gate ended: `{outcome: merged | refused | unread, reason, at}`
FILING_UNREAD_FOR = timedelta(hours=1)  # a gate that reads nothing this long leaves the filing to the unheld seat
GIVEN_BACK = "given_back"  # a closed handed pull request moved `read_from` back past the read end's base (TD-3122)
DAY_BEFORE = 24 * 3600  # a first run reads from the first-parent commit this many seconds before its base

AuditActName = Literal[
    "start", "offer-again", "rest", "measure", "measure-again", "measure-stale", "start-session", "nudge", "drop"
]
QUEUED_FOR = timedelta(minutes=60)  # a measure queued this long is begun again (§6 *Suites at once*'s bound)
STALE_PAST = timedelta(minutes=10)  # a running measure past its tools' timeouts and this, from its slot's take
PERSON_KEYS = ("person_reason", "person_since", "repeats", "dismissed")  # an `other`'s notice (§4.4b, TD-3040)
LEASE_PREFIX = "audit:"
SUPERSEDED = "superseded"  # a `drop` of a `list:` run another team's run came after (TD-3645)
FIX_PREFIX = "audit-fix/"  # a run's fix branch (§4.9c *An audit may fix the docs itself*, TD-3039)


def lease_ref(team: str, name: str) -> str:
    """The reference an audit run's holder claims, its lease: `audit:<team>/<audit>`."""
    return f"{LEASE_PREFIX}{team}/{name}"


def fix_branch(team: str, name: str, started_at: Any) -> str | None:
    """The run's fix branch, `audit-fix/<team>/<audit>/<start>`, its start the run record's `started_at` written
    `YYYYMMDDTHHMMSSZ` (§4.9c *An audit may fix the docs itself*, TD-3039): every run writes a start of its own, so no
    two runs share one. None where the start cannot be read."""
    at = instant(started_at)
    return None if at is None else f"{FIX_PREFIX}{team}/{name}/{at.strftime('%Y%m%dT%H%M%SZ')}"


def fixes_of(audit: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """An audit's `fixes: {paths, to}` where it has a usable one (a list of globs and a stage), else None."""
    raw = (audit or {}).get("fixes")
    if not isinstance(raw, Mapping) or not isinstance(raw.get("paths"), list) or not raw["paths"] or not raw.get("to"):
        return None
    return {"paths": [str(g) for g in raw["paths"]], "to": str(raw["to"])}


@dataclass(frozen=True)
class Clock:
    """An audit's `every`: `n` merged pull requests since the run's base, or `n` hours or days since its start; unit
    `never`, the audit turned off (TD-3644), `n` 0."""

    n: int
    unit: Literal["merged-pull-requests", "hours", "days", "never"]

    @property
    def off(self) -> bool:
        return self.unit == "never"


def clock(every: Any) -> Clock | None:
    """The clock an audit's `every` writes, or None for one the flow check would refuse."""
    text = str(every or "").strip()
    if not EVERY.fullmatch(text):
        return None
    if text == NEVER:
        return Clock(0, "never")
    n, unit = text.split(" ", 1)
    return Clock(int(n), unit)  # type: ignore[arg-type]  # EVERY admits only these units


@dataclass(frozen=True)
class AuditReading:
    """What the home read for one audit. `holder`: the run's holder as `stage_read.holder_on` reads it (None: not read,
    or the run has none). `merged_since`: pull requests merged since the run's base (None: not read)."""

    holder: Holder | None = None
    merged_since: int | None = None
    may_start: bool = False  # the team is started, inside its schedule and not held by the usage gate
    within_size: bool = True  # the team has room under its limit for one more session (§4.9d *Sessions at once*)
    measures: bool = False  # the audit has `coverage:`: the home measures before its session starts (TD-3040)
    agent_start: str = ""  # the host agent's own start, which a measure's `measure_by` names
    measure_bound: float = 0.0  # a running measure's tools' timeouts, in seconds
    listed: bool = False  # the audit has `list:`: its clock is the repo's and its last list may hold it (TD-3645)
    repo_run: Mapping[str, Any] | None = None  # `list:`: of its key's records under every team, the one started last
    born: datetime | None = None  # `list:` with no record: the default branch's first commit (None: not read)
    list_open: bool | None = None  # `list:`: whether the last list is still open (None: not read)


@dataclass(frozen=True)
class AuditAct:
    name: AuditActName
    case: str = ""
    counted: bool = True  # offer-again: whether this loss spends an offer


def _stamp(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def due(run: Mapping[str, Any], every: Clock, s: AuditReading, now: datetime) -> bool | None:
    """Whether the audit's clock has come round since `run` started; None where the count was not read, or the run's
    start cannot be read (a pass with no reading of the audit). One turned off never comes round."""
    if every.off:
        return False
    if every.unit == "merged-pull-requests":
        return None if s.merged_since is None else s.merged_since >= every.n
    start = instant(run.get("started_at"))
    if start is None:
        return None
    span = timedelta(hours=every.n) if every.unit == "hours" else timedelta(days=every.n)
    return now - start >= span


def _span(left: timedelta) -> str:
    """A wait as the team page words it: `2h 10m`, `3d 4h`, `25m` (never less than a minute)."""
    mins = max(1, int(left.total_seconds() // 60))
    days, rest = divmod(mins, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h" if hours else f"{days}d"
    return f"{hours}h {mins}m" if hours and mins else f"{hours}h" if hours else f"{mins}m"


def next_round(run: Mapping[str, Any] | None, every: Clock | None, merged_since: int | None, now: datetime) -> str:
    """When the audit next comes round, as the team page's *Beside the path* draws it beside its clock (§4.9d *The
    page*), read as `due` reads it: `due now` (its first run among them), `running now` while a run holds its lease,
    `n to go` on a `merged-pull-requests` clock, `in 2h 10m` on an hours' or days' one; `""` where it cannot be told (a
    clock the flow check refuses, a count or a start not read). `off` for an audit at `never`, whatever its record."""
    if every is None:
        return ""
    if every.off:
        return "off"
    if run is None:
        return "due now"  # due at once: its first run sets the base
    if run.get("holder"):
        return "running now"
    if measuring(run):
        return "measuring now"
    if every.unit == "merged-pull-requests":
        if merged_since is None:
            return ""
        left = every.n - merged_since
        return f"{left} to go" if left > 0 else "due now"
    start = instant(run.get("started_at"))
    if start is None:
        return ""
    left = start + (timedelta(hours=every.n) if every.unit == "hours" else timedelta(days=every.n)) - now
    return f"in {_span(left)}" if left > timedelta(0) else "due now"


def next_listed(every: Clock, s: AuditReading, team: str, owner: str, now: datetime) -> str:
    """`next_round` for a `list:` audit, whose clock is the repo's (§4.9d *The page*, TD-4101): read from `s.repo_run`,
    `owner`'s record, and never `due now` while something `due_listed` reads holds the start: `running now` for the
    team's own run, `waits for <team>'s run` for another's, a young repo's time left, and `waits for the last list`
    once the clock has come round and the list is open or could not be read. `""` where the clock cannot be told."""
    if every.off:
        return "off"
    run = s.repo_run
    if run is None:
        if s.born is None:
            return ""
        span = timedelta(hours=every.n) if every.unit == "hours" else timedelta(days=every.n)
        left = s.born + span - now
        return f"in {_span(left)}" if left > timedelta(0) else "due now"
    if run.get("holder"):
        return "running now" if owner == team else f"waits for {owner}'s run"
    got = next_round(run, every, None, now)
    return "waits for the last list" if got == "due now" and s.list_open is not False else got


def due_listed(every: Clock, s: AuditReading, now: datetime) -> bool | None:
    """Whether a `list:` audit is due (§4.9c *An audit looks for work that earns too little* → *When it starts*,
    TD-3645): by its `every` from the repo's newest start under its key, and with none only once the default branch's
    first commit is older than its clock's span; never while another team's run holds it or its last list is open.
    None where what decides it was not read."""
    if every.off:
        return False
    run = s.repo_run
    if run is not None and run.get("holder"):
        return False
    if run is None:
        if s.born is None:
            return None
        span = timedelta(hours=every.n) if every.unit == "hours" else timedelta(days=every.n)
        return now - s.born >= span
    if s.list_open is None:
        return None
    return False if s.list_open else due(run, every, s, now)


def holds_lease(run: Mapping[str, Any], s: AuditReading) -> bool:
    """Whether the run still holds its lease: it has a holder the home has not read as lost (§4.9c, act 6)."""
    if not run.get("holder"):
        return False
    return s.holder is None or not s.holder.lost


def choose(run: Mapping[str, Any] | None, every: Clock | None, s: AuditReading, now: datetime) -> AuditAct | None:  # noqa: C901 — TD-3724
    """The one act this pass takes on an audit whose last run is `run`, or None."""
    if every is None:
        return None  # a clock the flow check would refuse starts nothing
    if every.off:
        return off_act(run, s)
    if s.listed and run is not None and run.get("holder") and superseded(run, s.repo_run):
        return drop_act(s, SUPERSEDED)  # offered again, it could bring a second list before the person (TD-3645)
    if s.listed and (run is None or (not run.get("holder") and not measuring(run))):
        if s.may_start and s.within_size and due_listed(every, s, now):
            return AuditAct("start", "first" if run is None else "")
        return None
    if run is None:
        if s.measures:  # the home measures first, and the session starts once it is done (TD-3040)
            return AuditAct("measure", "first") if s.may_start else None
        return AuditAct("start", "first") if s.may_start and s.within_size else None  # due at once: sets the base
    if run.get("holder"):
        h = s.holder  # None: the holder was not read, so the run waits for a pass that reads it
        if h is None or not s.may_start:
            return None
        if not (h.lost or h.silent or h.ended_by_stop or h.stuck):
            return AuditAct("nudge") if h.nudge_due else None  # §4.9c act 4 *Nudged before it is replaced*, TD-3459
        if h.ended_by_stop:
            return AuditAct("offer-again", "stopped", counted=False)
        if h.killed and h.lost and not run.get("killed"):  # the machine ended it: no offer, once a run
            return AuditAct("offer-again", KILLED, counted=False)
        if h.full_disk and not run.get("full_disk"):  # a full temporary disk stopped it: no offer, once a run
            return AuditAct("offer-again", FULL_DISK, counted=False)
        if h.never_took and not run.get("never_took"):  # a start that never took spends no offer, once a run
            return AuditAct("offer-again", NEVER_TOOK, counted=False)
        case = "lost" if h.lost else "silent" if h.silent else NEVER_TOOK  # the last: stuck a second time in the run
        if int(run.get("offers") or 0) >= SECOND_LOSS:
            return AuditAct("rest", case)
        return AuditAct("offer-again", case)
    if measuring(run):
        return measure_act(run, s, now)
    if run.get("measure") == "done" and not run.get("ended"):  # measured: its session starts (TD-3040)
        return AuditAct("start-session") if s.may_start and s.within_size else None
    if not holds_lease(run, s) and s.may_start and due(run, every, s, now):
        if s.measures:
            return AuditAct("measure")
        return AuditAct("start") if s.within_size else None
    return None


def superseded(run: Mapping[str, Any], repo_run: Mapping[str, Any] | None) -> bool:
    """Whether `repo_run`, the repo's newest record under a `list:` audit's key, started after `run`: another team's
    run has come since (§4.9c *When it starts*, TD-3645)."""
    return repo_run is not None and str(repo_run.get("started_at") or "") > str(run.get("started_at") or "")


def drop_act(s: AuditReading, case: str = "") -> AuditAct | None:
    """The act on a held run that is never offered again: it may end, nudged as any is, and one that would be offered
    again is ended (`drop`), its case `case`, or how its session was lost."""
    h = s.holder
    if h is None or not s.may_start:
        return None
    if h.lost or h.silent or h.ended_by_stop or h.stuck:
        lost = "lost" if h.lost else "silent" if h.silent else "stopped" if h.ended_by_stop else NEVER_TOOK
        return AuditAct("drop", case or lost)
    return AuditAct("nudge") if h.nudge_due else None


def off_act(run: Mapping[str, Any] | None, s: AuditReading) -> AuditAct | None:
    """The act on an audit at `never` (§4.9c *`every: never` turns an audit off*, TD-3644): nothing starts, and a run
    under way may end, nudged as any is. One that would be offered again, or is being measured or waits for its
    session, is ended (`drop`), so its record holds nobody and its handed pull requests are read."""
    if run is None:
        return None
    if run.get("holder"):
        return drop_act(s)
    if measuring(run) or (run.get("measure") == "done" and not run.get("ended")):
        return AuditAct("drop", "off")
    return None


def dropped(run: Mapping[str, Any], act: AuditAct, now: datetime) -> dict[str, Any]:
    """The run ended with nothing offered again, of an audit at `never` (TD-3644) or one another team's run came after
    (`SUPERSEDED`, TD-3645): no holder and no measure, its start and base standing (§4.9c)."""
    off = "the audit is turned off"
    whys = {"off": off, SUPERSEDED: "another team's run of this audit started after it"}
    why = whys.get(act.case) or f"{act.case}, and {off}"
    out = {k: v for k, v in run.items() if k not in ("measure", "measure_by", "slot_at", "coverage")}
    return {**out, "holder": None, "ended": {"outcome": "lost", "reason": why, "at": _stamp(now)}}


def measure_act(run: Mapping[str, Any], s: AuditReading, now: datetime) -> AuditAct | None:
    """The act on a run being measured (§4.9c *A measure that waits is no failure*, TD-3040): one `queued` past 60
    minutes, or `queued` or `running` under an earlier start of the host agent, is begun again (`measure-again`); one
    `running` past its tools' timeouts and ten minutes from `slot_at` is stale (`measure-stale`), ending `other`."""
    if s.agent_start and run.get("measure_by") != s.agent_start:
        return AuditAct("measure-again", "restart")
    if run.get("measure") == "queued":
        start = instant(run.get("started_at"))
        return AuditAct("measure-again", "queued") if start is None or now - start >= QUEUED_FOR else None
    took = instant(run.get("slot_at"))
    if took is not None and now - took >= timedelta(seconds=s.measure_bound) + STALE_PAST:
        return AuditAct("measure-stale")
    return None


def queued(
    base: str, now: datetime, by: str, *, read_from: str | None = None, prior: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The run record a start under `coverage:` writes (§4.9c *The home measures before the session starts*,
    TD-3040): its base, `measure: queued`, `measure_by` the host agent's start, and no holder; what a start carries of
    the last record (`started`) it carries too."""
    out = started("", base, now, read_from=read_from, prior=prior)
    out.update({"holder": None, "offers": 0, "measure": "queued", "measure_by": by})
    return out


def measure_running(run: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """The record once its measure holds a suite slot: `measure: running` and `slot_at`, the slot's take."""
    return {**run, "measure": "running", "slot_at": _stamp(now)}


def measure_done(run: Mapping[str, Any], coverage: Mapping[str, Any]) -> dict[str, Any]:
    """The record once its measure is done: `measure: done` and its figures, which the next pass's session is told."""
    return {**run, "measure": "done", "coverage": dict(coverage)}


def same_measure(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> bool:
    """Whether two records are the same measure: its start, base and `measure_by` (a re-queue writes another)."""
    keys = ("started_at", "base", "measure_by")
    return bool(a) and bool(b) and all(a.get(k) == b.get(k) for k in keys)  # type: ignore[union-attr]


def read_its_range(run: Mapping[str, Any]) -> bool:
    """Whether the record's run ended in `READ`. Such a record holds no stop, though one ended by a copy older than
    #6794's build still keeps its `PERSON_KEYS` (TD-3968)."""
    ended = run.get("ended")
    return isinstance(ended, Mapping) and ended.get("outcome") in READ


def person_fields(run: Mapping[str, Any], reason: str, at: str) -> dict[str, Any]:
    """What an `other` of `reason` keeps on the record for its notice (§4.4b, TD-3040, TD-3599): a repeat of the same
    reason counts itself in `repeats` and keeps `person_since` and a Dismiss; another reason starts over, shown."""
    if run.get("person_reason") == reason:
        kept = {k: run[k] for k in PERSON_KEYS if k in run}
        return {**kept, "repeats": int(run.get("repeats") or 0) + 1}
    return {"person_reason": reason, "person_since": at, "repeats": 0}


def newest(records: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Of the records one audit's key has under the repo's teams, the one started last (§4.9c, TD-3645), or None."""
    got = [r for r in records if isinstance(r, Mapping)]
    return max(got, key=lambda r: str(r.get("started_at") or ""), default=None)


OTHERS_WAIT = timedelta(hours=24)  # how long another home's run under way holds an audit (§4.4c)


def under_way(run: Mapping[str, Any], now: datetime) -> bool:
    """Whether another team's last run of an audit is still to be waited for: not ended, and started within the last
    24 hours. Past that it reads as lost, so its range, which nobody is known to have read, is the next run's."""
    start = instant(run.get("started_at"))
    return not run.get("ended") and start is not None and now - start < OTHERS_WAIT


# what a team that takes an audit up reads of the run another made (§4.4c *An audit goes on from its last run*); the
# filing's mark, the notice and the size figures stay its own record's
CARRIED = ("started_at", "base", "read_from", "handed", "ended", GIVEN_BACK)


def carried(own: Mapping[str, Any] | None, last: Mapping[str, Any]) -> dict[str, Any]:
    """`own` record (None: none yet) as a start reads it where `last`, another team's, is the audit's last run."""
    out = {k: v for k, v in (own or {}).items() if k not in CARRIED and k != "holder"}
    out.update({k: deepcopy(last[k]) for k in CARRIED if k in last})
    return out


def with_ends(run: Mapping[str, Any], ends: Sequence[Mapping[str, Any]], last: Any) -> dict[str, Any]:
    """A `list:` run's record as it starts: the repo's `ends` carried on, and `last_start`, when the run before this
    one started under its key (None: none), which its session is told the day of (TD-3645)."""
    out = {k: v for k, v in run.items() if k not in ("ends", "last_start")}
    if ends:
        out["ends"] = [dict(e) for e in ends]
    if last:
        out["last_start"] = last
    return out


def without_end(run: Mapping[str, Any], end: Mapping[str, Any]) -> dict[str, Any]:
    """The record with `end`, a list whose filing pull request closed unmerged, dropped from its `ends`: it reached
    nobody, so the next run comes on the clock, with no range given back (TD-3645)."""
    keep = [e for e in run.get("ends") or [] if e != end]
    out = {k: v for k, v in run.items() if k != "ends"}
    if keep:
        out["ends"] = keep
    return out


def started(
    holder: str, base: str, now: datetime, *, read_from: str | None = None, prior: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The run record a start writes: a fresh run, its clock and count from now and `base`, reading from `read_from`
    (§4.9c *The run reads from `read_from` to its base*, TD-3037). The last run's `handed` pull requests are carried, as
    they still hold their ranges, and the last figures read of the code's size (`size`, TD-3675).
    A `prior` whose run ended in `READ` holds no stop, whatever fields it kept."""
    out: dict[str, Any] = {"started_at": _stamp(now), "holder": holder, "base": base, "offers": 1, "ended": None}
    if read_from:
        out["read_from"] = read_from
    if prior and prior.get("handed"):
        out["handed"] = list(prior["handed"])
    if prior and prior.get("size"):
        out["size"] = dict(prior["size"])
    if prior and prior.get(FILING_MERGE):  # a filing the gate still holds is the gate's until it ends (TD-3038)
        out.update({k: prior[k] for k in ("filing", "filing_head", FILING_MERGE) if k in prior})
    if prior and prior.get("person_reason") and not read_its_range(prior):  # an unread stop stands (§4.4b)
        out.update({k: prior[k] for k in PERSON_KEYS if k in prior})
    return out


def read_from_of(run: Mapping[str, Any] | None) -> str | None:
    """The commit the next run reads from, as the record keeps it: None where it has none (a first run, or a record
    kept before TD-3037), which the start then works out (`read_from_in`, or the 24-hour rule). A record whose run
    ended `findings-filed` or `nothing-found` reads from that run's base even where its `read_from` is another: an end
    written by a copy older than TD-3037's build (a rollback past it) leaves the start's (TD-3122). Only a closed
    pull request's range given back (`GIVEN_BACK`, `handed_back`) keeps an older one."""
    if not run:
        return None
    ended = run.get("ended")
    if isinstance(ended, Mapping) and ended.get("outcome") in READ and run.get("base") and not run.get(GIVEN_BACK):
        return str(run["base"])
    return str(run.get("read_from")) if run.get("read_from") else None


def read_from_in(versions: Iterable[Mapping[str, Any]]) -> str | None:
    """A record kept before `read_from` was: the base of the newest of its `versions` (newest first, as the state
    branch's history gives them) whose run ended `findings-filed` or `nothing-found`, or None, for the 24-hour rule."""
    for v in versions:
        ended = v.get("ended") if isinstance(v, Mapping) else None
        if isinstance(ended, Mapping) and ended.get("outcome") in READ and v.get("base"):
            return str(v["base"])
    return None


def measuring(run: Mapping[str, Any] | None) -> bool:
    """Whether the run is being measured before its session starts (§4.9c *Coverage*, TD-3040)."""
    return bool(run) and run.get("measure") in MEASURING  # type: ignore[union-attr]


def handed_back(  # noqa: C901 — TD-3724
    run: Mapping[str, Any], states: Mapping[int, str | None], older: Callable[[str, str], bool | None]
) -> dict[str, Any] | None:
    """The record once its `handed` pull requests are read on the forge (§4.9c *A handed-on pull request closed
    unmerged gives its range back*, TD-3037), or None where nothing changes. `states` is each item's pull request's
    state (`MERGED`, `CLOSED`, `OPEN`; None: not read); `older(a, b)` whether commit `a` is an ancestor of `b`
    (None: not read). A merged one is dropped; a closed one is dropped and moves `read_from` back to its own where
    that is older than the record's; an open or unread one stays. A record whose run holds its lease or is being
    measured is not the caller's to change, and nobody is told."""
    items = run.get("handed")
    if not isinstance(items, list) or not items:
        return None
    keep: list[Any] = []
    read_from = read_from_of(run)
    given: Any = run.get(GIVEN_BACK)
    for item in items:
        pr = _pr_of(item)
        state = states.get(pr) if pr is not None else None
        if state == "MERGED":
            continue
        if state != "CLOSED":
            keep.append(item)
            continue
        back = str(item.get("read_from") or "")
        if back and back != read_from:
            if read_from is None:
                read_from, given = back, pr
            else:
                is_older = older(back, read_from)
                if is_older is None:  # unread: the item waits for a pass that reads it
                    keep.append(item)
                    continue
                if is_older:
                    read_from, given = back, pr
    if keep == items:
        return None
    out = {**run, "handed": keep}
    if not keep:
        del out["handed"]
    if read_from:
        out["read_from"] = read_from
    if given:
        out[GIVEN_BACK] = given
    return out


def _pr_of(item: Any) -> int | None:
    try:
        return int(item.get("pr")) if isinstance(item, Mapping) else None
    except (TypeError, ValueError):
        return None


def again(run: Mapping[str, Any], holder: str, act: AuditAct, *, read_from: str | None = None) -> dict[str, Any]:
    """The same run offered to `holder`: its start and base stand, and a counted loss spends an offer. A start that
    never took, offered again free, marks the run `never_took: true`, which spends that run's free offer (TD-2910);
    a kill, `killed: true` (TD-2819); a full temporary disk, `full_disk: true` (TD-3461). A run
    started before `read_from` was is given `read_from`, which it was told."""
    offers = int(run.get("offers") or 0)
    out = {**run, "holder": holder, "offers": offers + 1 if act.counted else max(offers, 1)}
    if read_from and not run.get("read_from"):
        out["read_from"] = read_from
    if act.case == NEVER_TOOK and not act.counted:
        out["never_took"] = True
    if act.case == KILLED and not act.counted:
        out["killed"] = True
    if act.case == FULL_DISK and not act.counted:
        out["full_disk"] = True
    return out


def rested(run: Mapping[str, Any], act: AuditAct, base: str, now: datetime) -> dict[str, Any]:
    """The run ended by its second loss: no holder, and the clock and count running afresh from now and `base`."""
    why = f"{act.case or 'lost'} twice; the audit waits for its next clock"
    return {
        **run,
        "holder": None,
        "started_at": _stamp(now),
        "base": base,
        "ended": {"outcome": "lost", "reason": why, "at": _stamp(now)},
    }


def end_refusal(outcome: str, reason: str, filed: Sequence[str], fix_pr: int | None = None) -> str | None:
    """Why `ao stage end` refuses an audit's outcome, or None (§4.9c's outcome table): `findings-filed` names at least
    one entry filed in this run or gives a fix pull request (`--fix-pr`, taken with it alone), and `nothing-found` and
    `other` give a reason."""
    if outcome not in OUTCOMES:
        return f"`{outcome}` is no outcome of an audit; it ends with {', '.join(OUTCOMES)}"
    if fix_pr is not None and outcome != "findings-filed":
        return f"`--fix-pr` is taken with `findings-filed` alone, not with `{outcome}`"
    if outcome == "findings-filed" and fix_pr is None and not [t for t in filed if str(t).strip()]:
        return "`findings-filed` names at least one entry filed in this run, or its fix pull request with `--fix-pr`"
    if outcome != "findings-filed" and not reason.strip():
        return f"`{outcome}` needs a reason"
    return None


def finished(  # noqa: C901 — TD-3724
    run: Mapping[str, Any],
    outcome: str,
    reason: str,
    now: datetime,
    *,
    by: str = "",
    filing: int | None = None,
    filing_head: str | None = None,
    person: Mapping[str, Any] | None = None,
    waived: Sequence[str] | None = None,
    fix_pr: int | None = None,
    listed: bool = False,
    entry: str | None = None,
) -> dict[str, Any]:
    """The run ended by its session's outcome: no holder; its start and base stand, so the next clock runs from them.
    `by` is the session that ended it (a repeat of its call is answered from it). A `findings-filed` under `batch:`
    keeps its `filing` pull request and the head the end read, `filing_head`, marks it for the merge gate
    (`filing_merge`, *Findings worked together share an entry*, TD-3038) and hands it on with the run's `read_from`
    (TD-3037). `person` is an `other`'s notice fields (`person_fields`), which a run that reads its range drops,
    `waived` the waivers an end under `coverage:` gave (TD-3040). A fix pull request it handed on (`fix_pr`) is kept,
    and added to `handed` with the run's own `read_from`, which a close unmerged gives back (TD-3039).

    A `list:` audit (`listed`) keeps the end in `ends`, newest last, at most `ENDS_KEPT`: `{at, outcome, entry}`, and
    `pr`, its filing pull request, where it has one; its filing is handed to nobody's range (TD-3645)."""
    ended: dict[str, Any] = {"outcome": outcome, "reason": reason, "at": _stamp(now)}
    if by:
        ended["by"] = by
    out = {**run, "holder": None, "ended": ended}
    if person or outcome in READ:  # its notice goes at the next run that reads its range (§4.4b)
        out = {k: v for k, v in out.items() if k not in PERSON_KEYS}
    if person:
        out.update(person)
    if waived:  # the waivers the end accepted (*Coverage*, TD-3040)
        out["waived"] = list(waived)
    if filing is not None and filing_head:
        out.update({"filing": filing, "filing_head": filing_head, FILING_MERGE: {"since": _stamp(now)}})
        out.pop(FILING_GATE, None)
        if not listed:  # a list closed unmerged gives no range back
            item: dict[str, Any] = {"pr": filing}
            if run.get("read_from"):
                item["read_from"] = run["read_from"]
            out["handed"] = [*(i for i in run.get("handed") or [] if _pr_of(i) != filing), item]
    if listed and outcome in READ:
        end: dict[str, Any] = {"at": _stamp(now), "outcome": outcome, "entry": entry}
        if filing is not None:
            end["pr"] = filing
        out["ends"] = [*(run.get("ends") or []), end][-ENDS_KEPT:]
    out.pop("fix_pr", None)  # a later run's record names only its own
    if fix_pr is not None:
        out["fix_pr"] = fix_pr
        out["handed"] = [*(out.get("handed") or []), {"pr": fix_pr, "read_from": run.get("read_from")}]
    if outcome in READ and run.get("base"):  # the run read its range: the next reads from its base (TD-3037)
        out["read_from"] = run["base"]
    return out


def filing_merging(run: Mapping[str, Any] | None) -> int | None:
    """The filing pull request the home is to merge by the gate, while it is (§4.9c *Findings worked together share
    an entry*: the trigger for pull requests nobody holds skips it until the gate ends), or None."""
    if not run or not run.get(FILING_MERGE):
        return None
    return _pr_of({"pr": run.get("filing")})


def filing_ended(run: Mapping[str, Any], outcome: str, reason: str, now: datetime) -> dict[str, Any]:
    """The record once the gate on its filing pull request ended: `merged`, `refused` (for any cause) or `unread` (no
    reading for an hour), each but `merged` leaving the pull request to the seat for pull requests nobody holds."""
    out = {k: v for k, v in run.items() if k != FILING_MERGE}
    out[FILING_GATE] = {"outcome": outcome, "reason": reason, "at": _stamp(now)}
    return out


def filing_unread_long(run: Mapping[str, Any], now: datetime) -> bool:
    """Whether the gate on the run's filing has read nothing past `FILING_UNREAD_FOR` since the end marked it."""
    since = instant((run.get(FILING_MERGE) or {}).get("since"))
    return since is None or now - since >= FILING_UNREAD_FOR
