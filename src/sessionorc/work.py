"""Rule 8's and rule 9's readings (design §6 *Work for a team that wound down*, TD-227; *Finished
is the home's reading*, TD-241): whether a team wound down and whether a live one has finished,
each read once for the team card and for the home's tick alike, and what its members' lanes
gained since. Adapter-neutral and definition-free: `sessionorc` reads no org file, so a seat is the
record's `seat` field here and the definition's name on the card, and a test holds the two equal."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sessionorc import agent_common, naming
from sessionorc import ledger as ledger_mod
from sessionorc.agent_common import FINISHED_SETTLE
from sessionorc.models import Session, has_control, reference_of, winding

DEAD = ("exited", "closed")


def wound_down(sessions: list[dict[str, Any]], seats: Collection[str] = ()) -> str | None:
    """When a team's sessions all declared they were out of work, the latest of those instants
    (design §4.9a, §4.5a **Teams** strip, TD-053 step 6) — else None.

    *Nothing running* and *nothing left to run* are different facts about a team, and only the
    second is an answer: a team stopped by a person, by a clock or by a crash looks identical on the
    strip otherwise. The rule is deliberately all-or-nothing and reads the records rather than
    counting ledger rows, exactly as §4.9a asks: one member's exhaustion is not the team's, and a
    single session that never declared means the team stopped for some other reason. A team with no
    session carrying its badge has never run, or has been forgotten, and is neither.

    `seats` are the names the team's seats run under (§4.9b, TD-075 step 4, TD-098): a seat is empty
    or filled, never finished, so it never declares and is not counted. Nor is a manager the tick
    closed under rule 9 (`closed_for` says `finished`, §6): that rule's premise is a manager that
    never declared, and the team it wound down reads *wound down* all the same.
    """
    seen = [
        d if isinstance(d := s.get("out_of_work"), dict) else {}
        for s in sessions
        if s.get("name") not in seats and not closed_finished(s) and not sat_out(s) and not held_extra(s)
    ]
    if not seen or not all(d.get("at") for d in seen):
        return None
    # `str` before `max`: two declarations of different types would otherwise be a TypeError, and
    # the strip is on the same page as every card (review of PR #203)
    return max(str(d["at"]) for d in seen)


def closed_finished(record: Any) -> bool:
    """Whether a record is a manager rule 9 closed (design §6): `closed_for: {why: finished}`."""
    mark = record.get("closed_for") if isinstance(record, Mapping) else getattr(record, "closed_for", None)
    return isinstance(mark, Mapping) and mark.get("why") == "finished"


def sat_out(record: Any) -> bool:
    """Whether a record is a member its team's flow sat out (design §4.9c *Switching*): `closed_for: {why:
    sit_out}`, or a run-only member whose run ended, read the same way (`run_ended`, §4.9 *A member started
    from the form*, TD-1166). Rules 1, 2 and 7 never recreate it, rule 9 and `wound_down` pass over it
    whatever it declared, and rule 8 watches none of its lanes."""
    mark = record.get("closed_for") if isinstance(record, Mapping) else getattr(record, "closed_for", None)
    return isinstance(mark, Mapping) and mark.get("why") in ("sit_out", "run_ended")


def held_extra(record: Any) -> bool:
    """Whether a record is an extra not live (design §4.9 *Scaling with the work*, td-max, TD-1545): it
    carries `scale` and is closed or exited — held, an extra's one non-live state. The wound-down and finished
    readings pass over it as over a seat; a live extra of a worker line counts as a member."""
    return bool(_f(record, "scale")) and _f(record, "state") in DEAD


def crew(records: Iterable[Session]) -> list[Session]:
    """A team's own records: its unattended ones (§4.9 *A person in the team*) — a person's session
    in the team keeps nothing live and never winds it down. Every record the home holds, as the card
    reads every record the list gives it."""
    return [r for r in records if r.unattended]


def team_wound_down(records: Iterable[Session]) -> str | None:
    """`wound_down` over a team's records as the home holds them: none of its crew live, and every
    one that is not a seat — by the record's `seat` field — having declared `out_of_work`."""
    mine = crew(records)
    if any(r.state not in DEAD for r in mine):
        return None
    seats = {r.name for r in mine if r.seat is not None}
    said = [
        {"name": r.name, "out_of_work": r.out_of_work, "closed_for": r.closed_for, "scale": r.scale, "state": r.state}
        for r in mine
    ]
    return wound_down(said, seats)


def team_stopped(records: Iterable[Session]) -> dict[str, str] | None:
    """Whether a team **stopped** (design §6 rule 8 *A team that stopped*, TD-781): none of its crew live, not
    wound down (`team_wound_down`), and at least one crew record — `stopped_by`'s `{by, at}`, else None.
    Rule 8 never starts such a team, and reads its lanes all the same."""
    mine = crew(records)
    if not mine or any(r.state not in DEAD for r in mine) or team_wound_down(mine) is not None:
        return None
    return stopped_by(mine)


def record_end(r: Session) -> str | None:
    """A record's end (§6 rule 8 *A team that stopped*): its `ended.at` where `ended` stands, else `closer.at`,
    else `closed_at` — so a Close that tidies an exited card later does not move it; None where none is written."""
    for mark in (r.ended, r.closer):
        if isinstance(mark, Mapping) and mark.get("at"):
            return str(mark["at"])
    return r.closed_at or None


# The tick's closes that say a record's part is over (§4.4 *An ended unattended record goes by how it ended*, TD-3025):
# §4.9c act 5's finished close (`stage_start.FINISHED`, spelt here since `sessionorc` never imports `shiftlead`), §6
# rule 3's close of a seat with nothing due, and §6 rule 9's `_finished_close` words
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
    return _instant(record_end(r))


def begun_past(began: datetime, end: datetime) -> bool:
    """Whether a reading begun at `began` is surely past an end written as `end` (§4.4 *An ended unattended record goes
    by how it ended*, TD-3025): an end is stamped to the second (`now_iso`), so the record ended within the second it
    names, and only a reading begun in a later second is past it."""
    return began.replace(microsecond=0) > end


def _instant(v: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _how_stopped(r: Session) -> str | None:
    """One record's word on how its team stopped: `person`, `until`, or None for neither. Its end's own mark is
    `ended` where it stands, else `closer`: a Close after a kill never overrides the kill. The tick's close of a
    Wind down's member, a rule 9 close and a record's close of itself read `person` where its mark's `by` or its
    `wrapup_by` is the person's, and a manager's by the `wound_down_by` its close or `closed_for` carries (§4.9a
    *What it leaves*, TD-1898)."""
    mark = r.ended if isinstance(r.ended, Mapping) else r.closer if isinstance(r.closer, Mapping) else {}
    if mark.get("by") == "person":
        return "person"
    if mark.get("why") == "stop time":
        return "until"
    by, why = mark.get("by"), mark.get("why")
    held = r.closed_for if isinstance(r.closed_for, Mapping) else {}
    # a manager rule 9 closed after a Wind down carries who wound the run down (§4.9a *What it leaves*, TD-1898):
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
        _instant(r.wrapup_at)
        if r.wrapup_by == "person"
        else _instant(wind.get("at"))
        if wind.get("by") == "person"
        else None
    )
    clock = _instant(r.wrapup_sent_at)
    if mine and clock:
        return "person" if mine >= clock else "until"
    return "person" if mine else "until" if clock else None


def _seat_close(r: Session) -> bool:
    """Whether a record's end is rule 3's own close of a seat between questions (§6 rule 3 *A stopped team's seats
    are held*, TD-1564): no `ended`, and `closer.why` `seat`."""
    return not isinstance(r.ended, Mapping) and isinstance(r.closer, Mapping) and r.closer.get("why") == "seat"


def _current(records: Iterable[Session]) -> list[Session]:
    """A team's current crew records (§6 rule 8 *A team that stopped*): not superseded, not sat out, not run-only
    (§4.9 *A member started from the form*)."""
    return [r for r in crew(records) if not r.superseded_by and not sat_out(r) and not r.run_only]


def _last_word(current: Iterable[Session]) -> dict[str, Any] | None:
    """The team's word on its last end, rule 3's seat closes left out (§6 rule 3 *A stopped team's seats are
    held*): over the records whose end `record_end` reads, the newest end and those within `FINISHED_SETTLE` of it
    read by `_how_stopped` — `{by: person|until|other, at}`, `at` the newest end that remains; None where none
    remains. One reading for `stopped_by`'s `by` and `seats_held_by`, so a team's word and its seats' hold agree."""
    ends = [(r, at) for r in current if not _seat_close(r) and (at := _instant(record_end(r))) is not None]
    if not ends:
        return None
    last = max(at for _, at in ends)
    words = {_how_stopped(r) for r, at in ends if last - at <= FINISHED_SETTLE}
    by = "person" if "person" in words else "until" if "until" in words else "other"
    return {"by": by, "at": last.isoformat()}


def stopped_by(records: Iterable[Session]) -> dict[str, str]:
    """How a team stopped (§6 rule 8 *A team that stopped*): `{by, at}` over its **current** crew records (not
    superseded, not sat out, not run-only, §4.9 *A member started from the form*). `at` is the newest end among
    them all (`record_end`), rule 3's seat closes included, so a team of seats alone keeps a non-blank `at`; `by`
    is `_last_word`'s — rule 3's seat closes left out, read from the records whose end falls within
    `FINISHED_SETTLE` of the newest end that remains — the team's ending, not a member a person closed a day
    earlier, nor the tick closing an idle seat after it: `person` where one was ended by the person, else `until`
    where one was ended by the stop time, else `other` (and where no end remains)."""
    current = _current(records)
    ends = [at for r in current if (at := _instant(record_end(r))) is not None]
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
    held*): `{by, team, wound}` where `held_for` holds — `by` `seats_held_by`'s, `wound` whether the team reads wound
    down (`team_wound_down`) — else None. Read from the team's records, never from the stored `stop_held`."""
    if not (r.seat and r.team):
        return None  # never held: no scan of the team's records
    mine = [x for x in records if x.team == r.team]
    if not held_for(r, mine):
        return None
    word = seats_held_by(mine) or {}
    return {"by": word.get("by"), "team": r.team, "wound": team_wound_down(mine) is not None}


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


def finished_alone(records: Iterable[Session]) -> list[Session]:
    """The crew members that finished while their team runs on (design §6 rule 8 *A member that
    finished while its team runs on*, TD-457): not a seat, not the manager, `closed` or `exited`
    after declaring `out_of_work` — closed by rule 9's pass, by its manager or by itself — and not
    one a person closed (its `closer` names the person: *stopped*, left alone) or that was killed (a
    kill destroys the pane, `pane: False`, and writes no closer: never read as a finish), nor one its
    flow sat out, nor a record a successor took over. Only for a team that **runs on** — a seat or a
    member live: one with nobody live that is not wound down is *stopped*, which rule 8 never starts. A record a
    Wind down closed, or any ended one carrying its mark, is the team's ending, never one member's; and while a live
    record of the crew reads `winding`, none is returned (§4.9a *A wind-down closes its members*, TD-1898)."""
    mine = crew(records)
    if not any(r.state not in DEAD for r in mine):
        return []
    if any(r.state not in DEAD and winding(r) for r in mine):
        return []  # the team is being ended: no member that finished alone is replayed meanwhile (TD-1898)
    manager = manager_of(mine)
    return [
        r
        for r in mine
        if r.seat is None
        and r.scale is None  # an extra is filled by rules 3 and 14, never replayed by rule 8 (§4.9 td-max)
        and not (r.state == "exited" and r.pane is False)
        and r is not manager
        and r.state in DEAD
        and _said(r, "out_of_work")
        and not r.superseded_by
        and not sat_out(r)
        and (r.closer or {}).get("by") != "person"
        and (r.closer or {}).get("why") != "wind_down"  # a Wind down's close ends the team's run, never one member's
        and not r.wind_down  # a marked member that exited on its own after declaring (§4.9a, TD-1898)
    ]


def _f(r: Any, key: str) -> Any:
    """A record's field, off the home's `Session` or off the view a client was given."""
    return r.get(key) if isinstance(r, Mapping) else getattr(r, key, None)


def _said(r: Any, key: str) -> str | None:
    """The instant of a declaration on a record (`out_of_work`, `restart_wanted`), or None: a field
    another build left in any other shape is no declaration, never a raise (review of PR #203)."""
    d = _f(r, key)
    return str(d["at"]) if isinstance(d, Mapping) and d.get("at") else None


def manager_of(records: Collection[Any]) -> Any | None:
    """The team's manager among its own records, read without a definition (§6 rule 9): the record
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
        ref = reference_of(_f(e, "about"))
        sender = _f(e, "from_") if not isinstance(e, Mapping) else e.get("from")
        if closed or ref is None or not sender:
            continue
        out.setdefault(str(sender), []).append({"id": _f(e, "id"), "ref": ref, "bound": _f(e, "bound")})
    for qs in out.values():
        qs.sort(key=lambda q: (q["bound"] is None, str(q["bound"] or "")))
    return out


def bound_words(bound: Any) -> str:
    """A question's bound as a person reads it, in this host's clock (*09:57*); empty for none."""
    try:
        return datetime.fromisoformat(str(bound)).astimezone().strftime("%H:%M") if bound else ""
    except ValueError:
        return ""


def waiting_clause(name: str, questions: list[dict[str, Any]]) -> str:
    """A waiting member's clause in `finished`'s `why`: *designer-ao-1 waiting on the person: TD-222,
    until 09:57* — the sooner bound's question, in this host's clock, *and n more* for the rest; an
    `ask` has no bound and says none."""
    q = questions[0]
    until = f", until {hhmm}" if (hhmm := bound_words(q.get("bound"))) else ""
    more = f" and {len(questions) - 1} more" if len(questions) > 1 else ""
    return f"{name} waiting on the person: {q['ref']}{until}{more}"


def held_asks(
    records: Iterable[Any], home: str | None = None, seats: Collection[str] = ()
) -> dict[str, list[dict[str, Any]]]:
    """What each member waits on a reader for (design §6 rule 9 *Which members count*, TD-854): a
    member's declared `claimed` entries whose `pr` or `review_pr` is the `pr` of an ask from it that a
    seat among `records` holds in its `prs_waiting.asks` — a seat as `finished` reads one, a record with
    `seat` or named in `seats`; an ask a member holds holds nobody — keyed by the member's `id`, each
    `{seat, pr}`, the seat the holder's name, in the records' order. An ask's `from` names the member as
    `_waiting_claims`' `mine` does: the id, the host defaulting to `home`'s — so `records` are views
    addressed as the home addresses them (a node's member `id@host`, as `_finished_view` and the page's
    view give them), or the home's own `Session`s. Read from the records alone, so the tick and the
    page's view agree."""
    rows = list(records)

    def where(address: Any) -> tuple[str, str | None]:
        sid, host = naming.split_address(str(address or ""))
        return sid, host or home

    def asks(q: Any) -> Any:
        got = _f(q, "prs_waiting")  # a `Session`'s is a method, a view's the reading it was given
        return ((got(home=home) if callable(got) else got) or {}).get("asks") or ()

    held = [
        (str(_f(q, "name") or _f(q, "id")), where(a.get("from")), a.get("pr"))
        for q in rows
        if _f(q, "seat") is not None or _f(q, "name") in seats
        for a in asks(q)
        if isinstance(a, Mapping) and isinstance(a.get("pr"), int)
    ]
    out: dict[str, list[dict[str, Any]]] = {}
    if not held:
        return out
    for r in rows:
        prs = {
            n
            for e in _f(r, "progress") or ()
            if _f(e, "status") == "claimed" and _f(e, "source") == "declared"
            for n in (_f(e, "pr"), _f(e, "review_pr"))
            if isinstance(n, int)
        }
        me = where(_f(r, "id"))
        waits = [{"seat": seat, "pr": pr} for seat, frm, pr in held if frm == me and pr in prs]
        if waits:
            out[str(_f(r, "id"))] = waits
    return out


def held_clause(name: str, waits: list[dict[str, Any]]) -> str:
    """A member waiting on a reader, in `finished`'s `why`: *grinder-ao-1 waiting on techlead-ao-1:
    #2067*, the first such PR, *and n more* past one."""
    more = f" and {len(waits) - 1} more" if len(waits) > 1 else ""
    return f"{name} waiting on {waits[0]['seat']}: #{waits[0]['pr']}{more}"


def finished(
    records: Iterable[Any],
    seats: Collection[str] = (),
    waiting: Mapping[str, list[dict[str, Any]]] | None = None,
    home: str | None = None,
    skip: Collection[str] | None = None,
) -> dict[str, Any] | None:
    """Whether a live team has finished, read from the records carrying its badge and nothing else
    (design §6 rule 9, §4.9a *A team's finished is the home's reading*, TD-241) — the one reading
    the home's tick and the page's *concluded* both take, so the two never disagree. `records` are
    the home's `Session`s or the views a client holds; `{at, restart, names, why}`, or None for a
    team with no unattended session live, which is `wound_down`'s to describe.

    **It holds when `why` is empty.** `why` is one clause per unattended session that keeps the
    reading from holding, in the records' order — *grinder-dc-1 working*, *grinder-dc-2 idle, not
    declared* — which is the card's *not concluded:* line. `at` is the latest declaration counted,
    or None where nobody declared (a team whose only live sessions are its seats and its manager
    has finished too: nobody is working and nobody has anything to take). `restart` is whether a
    counted member asks for one: the page reads *concluded · restart wanted* then, and rule 9
    winds down only a team where it is false. `names` are the live sessions, which is what a
    Start, or the tick, would close.

    Who is what comes from the records: a person's session is `unattended: false` and counts for
    nothing; a seat is a record with `seat` (a client may add the names its definition gives the
    seats, `seats`, for a record written before the field); the manager is `manager_of`. Then:

    - a **seat** or the **manager**, when live, must be `idle` — declared or not; a seat never
      declares and the manager's word is a judgement about these same records;
    - an `idle` record carrying `subagents_live` (the view's reading, §4.2 *Working on its own*,
      TD-734) is working on its own, not idle: *grinder-dc-1 idle, subagent live*; so is one carrying
      `shells_live` (§4.2 *A background shell task*, TD-766): *grinder-dc-1 idle, shell live*;
    - a live **member** must be `idle` with `out_of_work` or `restart_wanted` on its record: one
      that declared and then took a turn is `working` with the word still there;
    - a dead member with `out_of_work` is counted; one `exited` with its pane and no declaration
      (rule 1's crash), or dead with `restart_wanted` (rule 2's), **blocks** the reading until that
      rule has acted, since a team about to have a member back has not finished; any other dead
      record, and a superseded one, is passed over;
    - a **member** carrying a Wind down's mark (`wind_down`, §4.9a *A wind-down closes its members*, TD-1898) is,
      live, *grinder-ao-1 winding down* in place of every test below, and, ended, passed over as a sat-out one is;
      the manager's own mark is inert and read as above;
    - a live member **waiting** on the person — `waiting` (`waiting_of` over the person inbox) holds
      a question from it, keyed by its `id` — blocks the reading whatever it declared, its clause
      naming the reference and the bound (§4.9a *Waiting is read, never declared*, TD-274). A
      caller that passes no `waiting` reads nobody as waiting;
    - a live member **waiting on a reader** — a record among `records` holds, in `prs_waiting`, its
      ask for a PR it claims (`held_asks`, `home` the host a bare address names) — blocks it too,
      after the person's: *grinder-ao-1 waiting on techlead-ao-1: #2067* (§6 rule 9, TD-854).

    `skip` (ids) — the busy seats a person's start leaves running (§4.9a *A busy seat is left alone*,
    TD-1569): each is left out of the live set before it is read, so it writes no clause and is not in
    `names`, while it still counts where others are read for it (`held_asks`, `manager_of`); a team whose
    only live records are skipped reads None.
    """
    records = list(records)
    readers = held_asks(records, home, seats)
    mine = [r for r in records if _f(r, "unattended") is not False and not _f(r, "superseded_by")]
    skipped = {str(x) for x in skip or ()}
    up = [r for r in mine if _f(r, "state") not in DEAD and str(_f(r, "id")) not in skipped]
    if not up:
        return None
    manager = manager_of(mine)
    said: list[str] = []
    restart = False
    why: list[str] = []
    for r in mine:
        if str(_f(r, "id")) in skipped:
            continue  # a busy seat the start leaves running: no clause (§4.9a, TD-1569)
        if sat_out(r) or held_extra(r):
            continue  # the flow sat it out (§4.9c), or an extra held (§4.9 td-max): passed over whatever it declared
        name, state = str(_f(r, "name") or _f(r, "id")), str(_f(r, "state"))
        live = state not in DEAD
        # an idle record whose own subagent runs is working on its own, not idle (§4.2, TD-734)
        alive = live and state == "idle" and bool(_f(r, "subagents_live"))
        shell = live and state == "idle" and not alive and bool(_f(r, "shells_live"))  # a shell's (TD-766)
        if r is manager or _f(r, "seat") is not None or _f(r, "name") in seats:
            if live and state != "idle":
                why.append(f"{name} {state}")
            elif alive:
                why.append(f"{name} idle, subagent live")
            elif shell:
                why.append(f"{name} idle, shell live")
            continue
        if _f(r, "wind_down"):
            # a member's Wind down mark (§4.9a *A wind-down closes its members*, TD-1898): live, it is being wound
            # down whatever it declared, and only the tick's own close ends it; ended, it is passed over
            if live:
                why.append(f"{name} winding down")
            continue
        wants, out = _said(r, "restart_wanted"), _said(r, "out_of_work")
        asked = (waiting or {}).get(str(_f(r, "id"))) if live else None
        if asked:
            why.append(waiting_clause(name, asked))
            continue
        if live and (held := readers.get(str(_f(r, "id")))):
            why.append(held_clause(name, held))
            continue
        if live:
            if state != "idle":
                why.append(f"{name} {state}")
            elif alive:
                why.append(f"{name} idle, subagent live")
            elif shell:
                why.append(f"{name} idle, shell live")
            elif wants is None and out is None:
                why.append(f"{name} idle, not declared")
            else:
                said.append(wants or out or "")
                restart = restart or wants is not None
        elif wants is not None:
            why.append(f"{name} {state}, restart wanted")
        elif out is not None:
            said.append(out)
        elif state == "exited" and _f(r, "pane"):
            why.append(f"{name} crashed")
    return {
        "at": max(said) if said and not why else None,
        "restart": restart,
        "names": sorted(str(_f(r, "name") or _f(r, "id")) for r in up),
        "why": why,
    }


def reread(
    member: Session, entries: list[Any], lane: list[str] | None = None, who: str | None = None
) -> tuple[dict[str, Any] | None, list[str]]:
    """The one reading of a lane's memory (design §6 rule 6 *`lane_seen` is the lane's memory, never
    the ledger's*, TD-407, TD-411), for rule 6 and rule 8 alike:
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


def gained(member: Session, entries: list[Any], who: str | None = None) -> list[str]:
    """The ids in a ledger reading that match `member`'s lane and are not in its `lane_seen` as
    `reread` prunes it, in the ledger's order; none before rule 6 has written `lane_seen`. `who` is the
    member's address, which a routed order's `for` names (TD-1705)."""
    return reread(member, entries, who=who)[1]
