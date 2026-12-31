"""The send's choice of record for a scaled seat (design §4.9 *Mail to a scaled seat*, §6 rule 3 *An extra seat*,
td-max, TD-1547): a seat and its extras are one seat, so mail addressed to the seat's name goes to its first free live
record in place order, else stays on the own record, else — the own record live and busy, no live record free, an
`ask` — fills the seat's lowest-placed held extra and lands there. Pure: the host agent (`MailMixin._seat_pick`)
reads the records, the gate and the host cap, and lands the mail; this module only reads what it is handed."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sessionorc.agent_common import on_its_own
from sessionorc.instants import instant
from sessionorc.models import DEAD, TOLD, Session, winding

BUSY = ("working", "needs-you")


@dataclass
class Choice:
    """Where the send lands: `to` the record's id; `fill` the held extra the send fills (it is `to`); `words` the
    keyword `mail.read_when` takes as `extras` (`{fill: name}`, `{waits: why}` or `{lands: True}`), or None."""

    to: str
    fill: Session | None = None
    words: dict[str, Any] | None = None


def line_of(r: Session) -> str:
    """The seat a record is an extra of (its `scale.line`), or '' — a record carrying `seat` alone is a seat's own."""
    return str(r.scale.get("line") or "") if r.seat is not None and isinstance(r.scale, dict) else ""


def place(r: Session, line: str) -> tuple[int, str]:
    """An extra's place among its seat's extras: the number its name carries after `<line>-`, read, never stored."""
    k = r.name[len(line) + 1 :] if (r.name or "").startswith(f"{line}-") else ""
    return (int(k) if k.isdigit() else 1 << 30, r.name or "")


def extras_in_place(own: Session, records: Iterable[Session]) -> list[Session]:
    """The seat's extras, lowest-placed first: records carrying `seat` whose `scale.line` names the own record's
    name, of its team and repo (as `mail.seat_records` reads them), never one superseded."""
    name = own.name
    out = [
        r
        for r in records
        if r is not own
        and r.id != own.id
        and line_of(r) == name
        and r.team == own.team
        and r.repo == own.repo
        and not r.superseded_by
    ]
    return sorted(out, key=lambda r: place(r, name))


def routes_to_extras(r: Session, why: str | None) -> bool:
    """Whether a seat's own record, unable for `why` (`seat_unable`), passes its asks to its extras first (§4.9b *A seat
    that cannot answer is routed around*, TD-1547): unable as `stalled?`, `exited` or closed; never `limited` or
    paused by the usage gate, whose profile the extras share. Nor where the seat is kept from running by a choice
    — `suspended` (only a person lifts it), `sat out` (its team dropped it) or `not supervised` (rule 3 fills no
    such seat): an extra filled from its launch record would run what was stopped. A fill or restart ceiling is the
    own record's: the extras' fills count in a group of their own, and rule 1 bounds their restarts."""
    if why is None or r.state not in ("stalled?", "exited", "closed") or r.gated:
        return False
    return why not in KEPT_FROM_RUNNING


KEPT_FROM_RUNNING = ("profile gated", "suspended", "sat out", "not supervised")


def stopping(r: Session, now: datetime) -> bool:
    """A wrap-up under way, its run's end passed, paused by the usage gate, or suspended: live and neither busy nor
    free (§4.9 *An own record that is live but neither busy nor free*)."""
    if winding(r) or r.gated or r.suspended:
        return True
    until = instant(r.run_until)
    return until is not None and until <= now


def unreported(r: Session) -> bool:
    """Filled and not yet reported on by any hook (§4.2: before its first hook): it reads its mailbox at its first
    turn, so it counts as free — a burst of asks fills one extra, not one each."""
    return r.hook_seen_at is None and r.confidence not in TOLD


def free(r: Session, now: datetime, *, away: bool = False) -> bool:
    """Free (§4.9 *Mail to a scaled seat*): live, reachable, not stopping, and idle at the composer — neither
    working (on its own included) nor waiting on the person — or filled and not yet reported on by any hook."""
    if r.state in DEAD or away or stopping(r, now):
        return False
    if r.state in ("working", "idle") and unreported(r):
        return True
    return r.state == "idle" and not on_its_own(r, now)


def busy(r: Session, now: datetime, *, away: bool = False) -> bool:
    """Busy: live, reachable, not stopping, and `working` (on its own included, §4.2) or `needs-you`."""
    if r.state in DEAD or away or stopping(r, now) or unreported(r):
        return False
    return r.state in BUSY or (r.state == "idle" and on_its_own(r, now))


def choose(
    own: Session,
    extras: list[Session],
    *,
    kind: str,
    now: datetime,
    root: str = "",
    pr: int | None = None,
    closes_seat_question: bool = False,
    away: Callable[[Session], bool] = lambda r: False,
    filling: Iterable[str] = (),
    evicting: Iterable[str] = (),
    held: list[Session] | None = None,
    guard: Callable[[Session], str | None] = lambda r: None,
    skip: str = "",
    unable: bool = False,
) -> Choice:
    """The record of the seat `own` (its extras `extras`, in place order) that takes mail of `kind`, in the order
    §4.9 *Mail to a scaled seat* gives:

    1. a `note`, and a `reply` that closes no question a record of the seat asked (`closes_seat_question`), goes to
       the own record alone, never moved — on a thread an extra answered too (§4.9: *the extras never see it*);
    2. on a thread (`root`) a live record of the seat sent or answered — its outbox holds an entry of the thread —
       that record keeps it;
    3. an `ask` carrying `pr` that a live record of the seat already holds an ask about stays with that record;
    4. the first free live record in place order — the own record, then the extras — a held extra the send is
       filling (`filling`) among them, one the eviction is closing (`evicting`) never;
    5. the own record not live (held, never filled, `exited`): the own record, filled on its cause as today;
    6. the own record live and busy, an `ask`: the lowest-placed of `held` (the held extras that may be filled,
       in place order) unless `guard` says why not (*host full, <n> live*, *its profile is paused*) or there is
       none (*every extra busy*) — then the own record, where it waits;
    7. the own record live and neither busy nor free (`limited`, `unreachable`, paused, wrapping up, `stalled?`):
       the own record, no extra filled.

    `skip` is the id of the ask being chosen again (the tick's mover): it is never its own reason to stay.

    `unable`: the own record cannot answer as `stalled?`, `exited` or closed (`routes_to_extras`, §4.9b *A seat that
    cannot answer is routed around*): an `ask` passes it over — no thread or `pr` ask it holds keeps the mail there,
    and with no live record free the lowest-placed held extra is filled as in 6, busy or not. Where none can be,
    the own record is returned with `waits`, and the send's road around the seat takes over."""
    filling, evicting = set(filling), set(evicting)
    seat = [own, *extras]

    ask = kind == "ask"
    passed = own.id if ask and unable else ""  # an unable own record holds no ask of the seat's

    if kind == "note" or (kind == "reply" and not closes_seat_question):
        return Choice(own.id)
    live = [r for r in seat if r.id not in evicting and r.id != passed and (r.state not in DEAD or r.id in filling)]
    if keeps := _keeper(own, live, ask=ask, root=root, pr=pr, skip=skip):
        return keeps
    takers = [r for r in seat if r.id not in evicting and r.id != passed]
    if first := _first_free(own, takers, now, ask=ask, away=away, filling=filling):
        return first
    if not passed and (own.state in DEAD or not ask or not busy(own, now, away=away(own))):
        return Choice(own.id)
    pool = [r for r in held or [] if r.id not in filling and r.id not in evicting]
    return _fill_held(own, pool, guard)


def _keeper(own: Session, live: list[Session], *, ask: bool, root: str, pr: int | None, skip: str) -> Choice | None:
    """The live record of the seat that keeps the mail (`choose`, 2 and 3): the one whose thread it is on, else, for
    an `ask` carrying `pr`, the one already holding an ask about it; None where none does."""
    if root:
        for r in live:
            if any(e.root == root for e in r.outbox):
                return Choice(r.id, words={"lands": True} if ask and r is not own else None)
    if ask and pr is not None:
        for r in live:
            if any(e.kind == "ask" and e.pr == pr and e.id != skip for e in r.inbox):
                return Choice(r.id, words={"lands": True} if r is not own else None)
    return None


def _first_free(
    own: Session,
    takers: list[Session],
    now: datetime,
    *,
    ask: bool,
    away: Callable[[Session], bool],
    filling: set[str],
) -> Choice | None:
    """The first of `takers`, in place order, that is free or is being filled (`choose`, 4); None where none is."""
    for r in takers:
        if r.id in filling:  # a held extra this home's send is filling now: it takes the burst, no second fill
            return Choice(r.id, words={"fill": r.name} if ask else None)
        if free(r, now, away=away(r)):
            return Choice(r.id, words={"lands": True} if ask and r is not own else None)
    return None


def _fill_held(own: Session, pool: list[Session], guard: Callable[[Session], str | None]) -> Choice:
    """The lowest-placed held extra of `pool`, filled (`choose`, 6), else the own record with why it waits."""
    if not pool:
        return Choice(own.id, words={"waits": "every extra busy"})
    why = guard(pool[0])
    if why:
        return Choice(own.id, words={"waits": why})
    return Choice(pool[0].id, fill=pool[0], words={"fill": pool[0].name})
