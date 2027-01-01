"""Readings of a record and of a team's records (design §6 rule 3 *A stopped team's seats are held*, §4.4 *An
ended unattended record goes by how it ended*, §4.9a *Waiting is read, never declared*): how a record ended, whether
its team's seats are held, and what each session waits on. Adapter-neutral and definition-free: `sessionorc` reads no
org file, so a seat is the record's `seat` field."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from sessionorc import agent_common
from sessionorc import ledger as ledger_mod
from sessionorc.agent_common import FINISHED_SETTLE
from sessionorc.instants import instant
from sessionorc.models import DEAD, Session, has_control, reference_of


def sat_out(record: Any) -> bool:
    """Whether a record is a member its team's flow sat out (design §4.9c *Switching*): `closed_for: {why:
    sit_out}`, or a run-only member whose run ended, read the same way (`run_ended`, §4.9 *A member started
    from the form*, TD-1166). Rules 1, 2 and 7 never recreate it."""
    mark = record.get("closed_for") if isinstance(record, Mapping) else getattr(record, "closed_for", None)
    return isinstance(mark, Mapping) and mark.get("why") in ("sit_out", "run_ended")


def held_extra(record: Any) -> bool:
    """Whether a record is an extra not live (design §4.9 *Scaling with the work*, td-max, TD-1545): it
    carries `scale` and is closed or exited — held, an extra's one non-live state. A live extra of a
    worker line counts as a member."""
    return bool(_f(record, "scale")) and _f(record, "state") in DEAD


def crew(records: Iterable[Session]) -> list[Session]:
    """A team's own records: its unattended ones (§4.9 *A person in the team*) — a person's session
    in the team keeps nothing live and never winds it down. Every record the home holds, as the card
    reads every record the list gives it."""
    return [r for r in records if r.unattended]


def record_end(r: Session) -> str | None:
    """A record's end (§6 rule 3 *How a team stopped*): its `ended.at` where `ended` stands, else `closer.at`,
    else `closed_at` — so a Close that tidies an exited card later does not move it; None where none is written."""
    for mark in (r.ended, r.closer):
        if isinstance(mark, Mapping) and mark.get("at"):
            return str(mark["at"])
    return r.closed_at or None


# The tick's closes that say a record's part is over (§4.4 *An ended unattended record goes by how it ended*, TD-3025):
# §4.9c act 5's finished close (`stage_start.FINISHED`, spelt here since `sessionorc` never imports `shiftlead`), §6
# rule 3's close of a seat with nothing due, and the tick's `_finished_close` words
CLEAN_CLOSE = frozenset(
    {"its part is over", "seat", "finished", "out_of_work", "retired", "sit_out", "extra_dropped", "wind_down"}
)
CLEAN_TOOL = ("prompt_input_exit", "logout")  # the tool's own quit, as `killed.machine_ended` reads it (§4.2)


def clean_end(r: Session) -> bool:
    """Whether a record ended cleanly (§4.4 *An ended unattended record goes by how it ended*, TD-3025): a close with
    no `ended`, by the tick, whose why is in `CLEAN_CLOSE`; or an exit with nothing wrong (`ended.how` `pane` with
    code 0, or `tool` with a reason in `CLEAN_TOOL`) whose closer, if any, is in `CLEAN_CLOSE`. Every other end is
    abnormal."""
    closer = r.closer if isinstance(r.closer, Mapping) else None
    ended = r.ended if isinstance(r.ended, Mapping) else None
    if ended is None:
        return (
            r.state == "closed"
            and closer is not None
            and closer.get("by") == "tick"
            and closer.get("why") in CLEAN_CLOSE
        )
    how, code = ended.get("how"), ended.get("code")
    quit_ = how == "tool" and ended.get("reason") in CLEAN_TOOL
    if not (quit_ or (how == "pane" and isinstance(code, int) and not isinstance(code, bool) and code == 0)):
        return False
    return closer is None or closer.get("why") in CLEAN_CLOSE


def holds_mail(r: Session) -> bool:
    """Whether a record holds mail its name's next run would read: an open `ask` or `steer` it sent, or an unread
    inbox entry not from `system` (§4.4 *The keep*)."""
    return r.sent_open() > 0 or any(not e.read_at and e.from_ != "system" for e in r.inbox)


def keep_of(r: Session, settings: Mapping[str, Any]) -> timedelta:
    """How long after its end an unattended ended record is kept (§4.4 *The keep*, TD-3025): nothing for a clean end,
    `unattended_keep` minutes for any other, and `CLOSED_KEEP` for either where it holds mail (`holds_mail`)."""
    if holds_mail(r):
        return agent_common.CLOSED_KEEP
    if clean_end(r):
        return timedelta(0)
    from sessionorc import settings as settings_mod  # here: `settings` imports `store`, which imports this

    return timedelta(minutes=settings_mod.unattended_keep(dict(settings)))


def end_at(r: Session) -> datetime | None:
    """`record_end` as an instant (a time with no zone is UTC), or None where none is written or it cannot be read."""
    return instant(record_end(r))


def begun_past(began: datetime, end: datetime) -> bool:
    """Whether a reading begun at `began` is surely past an end written as `end` (§4.4 *An ended unattended record goes
    by how it ended*, TD-3025): an end is stamped to the second (`now_iso`), so the record ended within the second it
    names, and only a reading begun in a later second is past it."""
    return began.replace(microsecond=0) > end


def _how_stopped(r: Session) -> str | None:
    """One record's word on how its team stopped: `person`, `until`, or None for neither. Its end's own mark is
    `ended` where it stands, else `closer`: a Close after a kill never overrides the kill. The tick's close of a
    Wind down's member, an older record's rule 9 close and a record's close of itself read `person` where its
    mark's `by` or its `wrapup_by` is the person's, and a manager's by the `wound_down_by` its close or
    `closed_for` carries (§4.9a
    *What it leaves*, TD-1898)."""
    mark = r.ended if isinstance(r.ended, Mapping) else r.closer if isinstance(r.closer, Mapping) else {}
    if mark.get("by") == "person":
        return "person"
    if mark.get("why") == "stop time":
        return "until"
    by, why = mark.get("by"), mark.get("why")
    held = r.closed_for if isinstance(r.closed_for, Mapping) else {}
    # a record written before TD-4749: a manager closed after a Wind down carries who wound the run
    # down (§4.9a *What it leaves*, TD-1898):
    # on the tick's close, or on `closed_for` where it closed itself after the line — ahead of the own-id reading
    if by == "tick" and why == "finished" and mark.get("wound_down_by") == "person":
        return "person"
    if held.get("why") == "finished" and held.get("wound_down_by") == "person":
        return "person"
    wind = r.wind_down if isinstance(r.wind_down, Mapping) else {}
    if (by == "tick" and why in ("wind_down", "finished")) or (by and by == r.id):
        # the tick's close of a marked member or after a wrap-up, or a record that closed itself: the person's where
        # the mark or the wrap-up, as it stands, is theirs
        return "person" if "person" in (wind.get("by"), r.wrapup_by) else None
    if by:
        return None  # ended by a session, or by the tick for another cause
    # it ended naming nobody: after a wrap-up, the person's (Wind down, Wrap up) or the stop time's own; a mark the
    # person's later send left when it cleared `wrapup_at` stands for it
    mine = (
        instant(r.wrapup_at)
        if r.wrapup_by == "person"
        else instant(wind.get("at"))
        if wind.get("by") == "person"
        else None
    )
    clock = instant(r.wrapup_sent_at)
    if mine and clock:
        return "person" if mine >= clock else "until"
    return "person" if mine else "until" if clock else None


def _seat_close(r: Session) -> bool:
    """Whether a record's end is rule 3's own close of a seat between questions (§6 rule 3 *A stopped team's seats
    are held*, TD-1564): no `ended`, and `closer.why` `seat`."""
    return not isinstance(r.ended, Mapping) and isinstance(r.closer, Mapping) and r.closer.get("why") == "seat"


def _current(records: Iterable[Session]) -> list[Session]:
    """A team's current crew records (§6 rule 3 *How a team stopped*): not superseded, not sat out, not run-only
    (§4.9 *A member started from the form*)."""
    return [r for r in crew(records) if not r.superseded_by and not sat_out(r) and not r.run_only]


def _last_word(current: Iterable[Session]) -> dict[str, Any] | None:
    """The team's word on its last end, rule 3's seat closes left out (§6 rule 3 *A stopped team's seats are
    held*): over the records whose end `record_end` reads, the newest end and those within `FINISHED_SETTLE` of it
    read by `_how_stopped` — `{by: person|until|other, at}`, `at` the newest end that remains; None where none
    remains. One reading for `stopped_by`'s `by` and `seats_held_by`, so a team's word and its seats' hold agree."""
    ends = [(r, at) for r in current if not _seat_close(r) and (at := instant(record_end(r))) is not None]
    if not ends:
        return None
    last = max(at for _, at in ends)
    words = {_how_stopped(r) for r, at in ends if last - at <= FINISHED_SETTLE}
    by = "person" if "person" in words else "until" if "until" in words else "other"
    return {"by": by, "at": last.isoformat()}


def stopped_by(records: Iterable[Session]) -> dict[str, str]:
    """How a team stopped (§6 rule 3 *How a team stopped*): `{by, at}` over its **current** crew records (not
    superseded, not sat out, not run-only, §4.9 *A member started from the form*). `at` is the newest end among
    them all (`record_end`), rule 3's seat closes included, so a team of seats alone keeps a non-blank `at`; `by`
    is `_last_word`'s — rule 3's seat closes left out, read from the records whose end falls within
    `FINISHED_SETTLE` of the newest end that remains — the team's ending, not a member a person closed a day
    earlier, nor the tick closing an idle seat after it: `person` where one was ended by the person, else `until`
    where one was ended by the stop time, else `other` (and where no end remains)."""
    current = _current(records)
    ends = [at for r in current if (at := instant(record_end(r))) is not None]
    if not ends:
        return {"by": "other", "at": ""}
    word = _last_word(current)
    return {"by": word["by"] if word else "other", "at": max(ends).isoformat()}


def seats_held_by(records: Iterable[Session]) -> dict[str, str] | None:
    """Whether one team's seats are **held** (§6 rule 3 *A stopped team's seats are held*, TD-1564): None while
    any of its crew is live (not `DEAD`; `scheduled` is live); else `_last_word` over its current crew records,
    `{by, at}` where it says `person` or `until`, `at` the last end it read — else None (a crash given up, a kill by
    a session, members that finished and were closed, or none but rule 3's own seat closes). It reads ends, never
    whether the team wound down."""
    mine = crew(records)
    if not mine or any(r.state not in DEAD for r in mine):
        return None
    word = _last_word(_current(mine))
    if word is None or word["by"] not in ("person", "until"):
        return None
    return word


def held_words(r: Session, records: Iterable[Session]) -> dict[str, Any] | None:
    """What `mail.read_when` is told of a held seat (§4.10 *When it is read*, §6 rule 3 *A stopped team's seats are
    held*): `{by, team}` where `held_for` holds — `by` `seats_held_by`'s — else None. Read from the team's records,
    never from the stored `stop_held`."""
    if not (r.seat and r.team):
        return None  # never held: no scan of the team's records
    mine = [x for x in records if x.team == r.team]
    if not held_for(r, mine):
        return None
    word = seats_held_by(mine) or {}
    return {"by": word.get("by"), "team": r.team}


def held_for(r: Session, records: Iterable[Session]) -> bool:
    """Whether a record is a **held** seat (§6 rule 3 *A stopped team's seats are held*): a seat (`seat` set),
    supervised, unattended, neither suspended nor sat out, carrying a `team`, whose team's `seats_held_by` gives a
    word. `records` may hold every team's: the team's own are read. The single test for the fill's hold,
    `stop_held`, `seats_held` and the reply line (§4.10)."""
    if not (r.seat and r.supervised and r.unattended and r.team) or r.superseded_by or r.suspended:
        return False
    if r.sit_out or sat_out(r):
        return False
    return seats_held_by([x for x in records if x.team == r.team]) is not None


def _f(r: Any, key: str) -> Any:
    """A record's field, off the home's `Session` or off the view a client was given."""
    return r.get(key) if isinstance(r, Mapping) else getattr(r, key, None)


def _said(r: Any, key: str) -> str | None:
    """The instant of a declaration on a record (`out_of_work`, `restart_wanted`), or None: a field
    another build left in any other shape is no declaration, never a raise (review of PR #203)."""
    d = _f(r, key)
    return str(d["at"]) if isinstance(d, Mapping) and d.get("at") else None


def manager_of(records: Collection[Any]) -> Any | None:
    """The team's manager among its own records, read without a definition (§6 rule 2 *A person's restart*): the record
    that holds `control` and that the team's other records list in `controllers`. Where a lead
    under the manager fits too (manager → lead → worker), it is the one no other such record
    controls; the first by name where that still leaves two. None where a person leads the team.
    Only the team's own records are read: a manager carrying another badge, which no team start
    produces, is not found, and a lead under it would be read as the manager."""
    named = {str(c) for r in records for c in (_f(r, "controllers") or []) if str(c) != str(_f(r, "id"))}
    fit = [r for r in records if has_control(_f(r, "capabilities")) and str(_f(r, "id")) in named]
    ids = {str(_f(r, "id")) for r in fit}
    top = [r for r in fit if not ids & ({str(c) for c in (_f(r, "controllers") or [])} - {str(_f(r, "id"))})]
    return min(top or fit, key=lambda r: str(_f(r, "name") or _f(r, "id")), default=None)


WAITING_KINDS = ("ask", "steer")  # the questions a member can wait on the person's answer to (§4.9a)


def waiting_of(entries: Iterable[Any]) -> dict[str, list[dict[str, Any]]]:
    """What each session waits on (design §4.9a *Waiting is read, never declared*, TD-274): from the
    person inbox's entries — the home's `MailEntry`s or a client's dicts — the open `ask`s and
    `steer`s whose `about` names a reference (`reference_of`'s two shapes; prose holds nothing), keyed
    by the sender as the inbox names it, each `{id, ref, bound}`, the sooner bound first and an
    `ask`'s, which has none, last. Read on every call and never stored."""
    out: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        if _f(e, "kind") not in WAITING_KINDS:
            continue
        closed = _f(e, "closed_reason") or _f(e, "closed_by") or _f(e, "expired_at")
        ref = reference_of(_f(e, "about"), _f(e, "repo"))
        sender = _f(e, "from_") if not isinstance(e, Mapping) else e.get("from")
        if closed or ref is None or not sender:
            continue
        out.setdefault(str(sender), []).append({"id": _f(e, "id"), "ref": ref, "bound": _f(e, "bound")})
    for qs in out.values():
        qs.sort(key=lambda q: (q["bound"] is None, str(q["bound"] or "")))
    return out


def reread(
    member: Session, entries: list[Any], lane: list[str] | None = None, who: str | None = None
) -> tuple[dict[str, Any] | None, list[str]]:
    """The one reading of a lane's memory (design §6 rule 6 *`lane_seen` is the lane's memory, never
    the ledger's*, TD-407, TD-411), rule 6's:
    `member`'s `lane_seen` pruned of every id the reading holds and `lane` (the member's own when
    not given) no longer matches — its `dropped` mark with it — and the ids that match now and the
    pruned memory lacks, in the reading's order. An id the reading does not hold is kept: an entry
    absent from the file is archived, or the checkout's moment, never the lane's. The memory comes
    back as the record's own object when nothing was pruned, else a new one, so a caller writes
    only what changed; `(None, [])` before rule 6 has written `lane_seen`, since there is nothing to
    be new against. Reads only: the caller writes."""
    seen = member.lane_seen
    if seen is None:
        return None, []
    lane = member.lane if lane is None else lane
    held: set[str] = set()
    matching: list[str] = []
    for e in entries:
        if not (isinstance(e, dict) and e.get("id")):
            continue
        i = str(e["id"])
        held.add(i)
        if i not in matching and ledger_mod.lane_matches(lane, e, member.team, who):
            matching.append(i)
    ids = list(seen.get("ids") or [])
    left = {i for i in ids if i in held and i not in matching}
    if left:
        seen = {**seen, "ids": [i for i in ids if i not in left]}
        dropped = seen.get("dropped")
        if isinstance(dropped, dict) and any(i in dropped for i in left):
            seen["dropped"] = {i: at for i, at in dropped.items() if i not in left}
    kept = set(seen.get("ids") or [])
    return seen, [i for i in matching if i not in kept]
