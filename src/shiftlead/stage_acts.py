"""Which one act the tick takes on a stage record (design §4.9c *The home acts only where no session will*, TD-2051).

A pure decision: `choose` is given a record and what the home has read about its entry, and names the first act whose
condition holds, so two acts never meet on one record. It reads nothing and writes nothing; making an act is a later
slice of TD-2051, and the sixth act, starting an audit, is TD-2053's.

Reconcile's cases are named in `Act.case`. An act that starts a session is withheld unless the team may start one, and
what is withheld is not passed on to a later act: the record waits for the next pass.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sessionorc.agent_common import STAGE_NUDGE_AFTER
from sessionorc.instants import instant
from shiftlead.stage_work import EntryWork, may_carry

SILENT_AFTER = timedelta(hours=2)
NEVER_TOOK_AFTER = timedelta(minutes=10)  # a live holder at its composer that never took a turn is stuck (TD-2642)
NEVER_TOOK = "never-took"
KILLED = "killed"  # a holder the machine ended, offered again free once a stage (TD-2641, built by TD-2819)
FULL_DISK = "full-disk"  # a holder a full temporary disk stopped, offered again free once a stage (TD-3461)
CLOSED_KEPT = timedelta(days=30)
SECOND_LOSS = 2

ActName = Literal["reconcile", "answer", "pass", "offer-again", "offer", "nudge"]


@dataclass(frozen=True)
class Holder:
    """What the home read of a record's holder. `held`: stopped, paused or being moved to another login, and still
    there, so its entry waits with it. `stopped`: its session was ended by a Stop or a hold, which spends no offer.
    `never_took`: its session has taken no turn since it was created, as a record a hook reaches reads it (§4.9c act
    4, TD-2642); `at_composer` and `age` (since it was created) say whether a live one is stuck there. `killed`: its
    session was ended by the machine (`sessionorc.killed.machine_ended`), which spends no offer once a stage (§4.9c act
    4 *A kill counts no offer, once a stage*, TD-2819).

    The nudge (§4.9c act 4 *Nudged before it is replaced*, TD-3459): `told`, its state is the tool's own word; `rest`,
    for one reading `idle`, when its rest began (`agent_common.stage_rest`), and then `idle_for` runs from it;
    `nudgeable`, a line can go in (told, a composer its adapter reads, fewer than `STAGE_NUDGES` lines this run, and,
    for a node, the home's build, which the pass learns from the call's answer); `tried_for`, how long since this
    rest's line was first tried (None: not tried); `nudged`, this rest's line went in.

    A full temporary disk (§4.9c act 4 *A full temporary disk holds the act*, TD-3461): `full`, a spell is open on its
    host, so a live one is neither nudged, silent nor stuck (nor lapsed, `lease_lapsed` False); `silent_for`, Silent's
    clock where a spell's end moved it (None: `idle_for`), which leaves `idle_for`, the nudge's own, as it was;
    `spell_stopped`, its rest began in a spell, so its line is due at once; `full_disk`, its Silent's clock, the
    spell's end left out, began in a spell, so its loss is `full-disk`."""

    ended: bool = False
    lease_lapsed: bool = False
    held: bool = False
    stopped: bool = False
    person: bool = False
    idle_for: timedelta = timedelta(0)
    waiting: bool = False  # an open ask or wait of its own
    permission: bool = False
    never_took: bool = False
    at_composer: bool = False  # the session reads `idle`
    age: timedelta = timedelta(0)
    killed: bool = False
    told: bool = False
    rest: datetime | None = None
    nudgeable: bool = False
    tried_for: timedelta | None = None
    nudged: bool = False
    full: bool = False
    silent_for: timedelta | None = None
    spell_stopped: bool = False
    full_disk: bool = False

    @property
    def _quiet(self) -> bool:
        """Live, unattended, not held or stopped, with nothing it waits on and no prompt pending."""
        return not (self.person or self.held or self.stopped or self.ended or self.waiting or self.permission)

    @property
    def at_rest(self) -> bool:
        """At rest (§4.9c act 4 *Nudged before it is replaced*): quiet and reading `idle` by the tool's own word, and
        not one whose start never took, which has its own ten minutes."""
        return self._quiet and self.at_composer and self.told and not self.never_took

    @property
    def nudge_due(self) -> bool:
        """At rest `STAGE_NUDGE_AFTER`, with a line that can go in and none gone in for this rest."""
        due = self.spell_stopped or self.idle_for >= STAGE_NUDGE_AFTER
        return self.at_rest and self.nudgeable and not self.nudged and not self.full and due

    @property
    def _nudge_holds_silent(self) -> bool:
        """Silent comes after the nudge for one at rest: until this rest's line was first tried `STAGE_NUDGE_AFTER`
        ago, the run's last line among them; one never tried holds it only where a line can go in. A `later` is no
        try."""
        if not self.at_rest:
            return False
        return self.nudgeable if self.tried_for is None else self.tried_for < STAGE_NUDGE_AFTER

    @property
    def lost(self) -> bool:
        return not self.person and not self.held and not self.stopped and (self.ended or self.lease_lapsed)

    @property
    def ended_by_stop(self) -> bool:
        return self.ended and self.stopped and not self.held

    @property
    def silent(self) -> bool:
        return (
            not self.person
            and not self.held
            and not self.stopped
            and not self.ended
            and not self.waiting
            and not self.permission
            and not self.full
            and (self.idle_for if self.silent_for is None else self.silent_for) >= SILENT_AFTER
            and not self._nudge_holds_silent
        )

    @property
    def stuck(self) -> bool:
        """A live holder that never took a turn and has sat at its composer `NEVER_TOOK_AFTER` since its create: its
        brief typed and never submitted, or never typed (§4.9c act 4, TD-2642)."""
        return (
            self.never_took
            and self.at_composer
            and not self.person
            and not self.held
            and not self.stopped
            and not self.ended
            and not self.waiting
            and not self.permission
            and not self.full
            and self.age >= NEVER_TOOK_AFTER
        )


@dataclass(frozen=True)
class Reading:
    """What the home read about one entry, from the forge, the ledger, the board, its flow and its sessions."""

    entry: Literal["open", "archived"] = "open"
    pr_state: Literal["open", "merged", "closed"] | None = None
    head: str | None = None  # the open pull request's head, which a passed stage's move to merge carries
    renumbered_to: str | None = None
    design: bool = False
    live_check: bool = False  # the entry's `Kind:` is `live-check` (§4.9c *A live check under a flow*)
    group: str | None = None  # the kind of the entry's `Group:` (§4.9c *A build ends each finding, …*)
    open_parts: int = 0
    had_parts: bool = False
    wait_lines: int = 0  # the entry Log's `build waits:` lines on the default branch (§4.9c)
    archive_open: bool = False  # the home's own pull request archiving this entry is open
    merge_running: bool = False
    team_moved: bool = False
    sent_backs: int = 0  # the entry Log's `sent back to design` lines (§4.4b)
    # **Back to design…** closes the build's open pull requests first: a moved repo's record that a build wrote (§4.9c)
    back_aside: bool = False
    stage_known: bool = True
    flow_current: bool = True
    gate: bool = False  # the entry carries the home's `decision` gate
    lifted: str | None = None  # the label of the person's answer that lifted it
    lifted_for: str | None = None  # the nonce of the question that answer lifted, from the entry's Log
    mark: str | None = None  # the nonce of the entry Log's last `asked by the stage record:` note
    lifts: int = 0  # the entry Log's lifts of the gate, labelled or not
    go: bool = False  # the last of those lifts is a design's Go (`gatesweep.is_go`)
    landing_rests: bool = False  # the record's last refused landing was tried under an hour ago (the home's memory)
    nothing_to_read: bool = False  # an `only-when` stage with nothing to read
    holder: Holder | None = None
    may_start: bool = False  # the team is started, inside its schedule and not held by the usage gate
    within_size: bool = False
    # its gates, or an entry that still blocks it and the record's `answer_over` does not hold, keep it waiting, so a
    # record with no holder takes no *Pass* and no *Offer* (§4.9c *An entry that waits is offered no session*)
    entry_waits: bool = False
    # what of its `Blocked by:` still blocks it besides gates and decisions (`workorders.blocked_behind`), which an
    # offered answer writes on the record as `answer_over`
    behind: tuple[str, ...] = ()
    holds_new: bool = False  # the team is over a Balance line, so no entry without a stage record is offered (§4.9d)
    pickable: bool = False
    work: EntryWork = EntryWork("none")
    at_review: bool = False  # the record's stage is a review stage of its flow
    # the record's pull request is another login's the person has not handed over (§4.4c *One account on the code host*)
    pr_theirs: bool = False
    carried_open: bool = False  # a moved entry's carried work is still live, and it was not archived since the move
    # a record marked `set_aside_from`: a live session of a build stage of this entry remains, or a node that may hold
    # one is unread (§4.9c *The build's session has gone first*)
    build_live: bool = False


@dataclass(frozen=True)
class Act:
    name: ActName
    case: str = ""
    counted: bool = True  # offer-again: whether this loss spends an offer
    work: EntryWork | None = None  # offer: the open pull request an entry's first record carries


_SETTLED = "settled"  # reconcile found the record as it should be, and no later act may take it


def _gates_wait(record: Mapping[str, Any]) -> bool:
    """Whether the record's question is a standing decision it adopted, or the one set again in its place, whose wait
    is the gate's alone (§4.9c *A decision already standing is adopted, never asked over*, TD-3029)."""
    asked = record.get("asked") or {}
    return bool(asked.get("adopted") or asked.get("kept"))


def _merged(record: Mapping[str, Any], s: Reading) -> str | None:
    waits = record.get("waits")
    if waits == "person" and _gates_wait(record):  # only the gate's answer moves it
        return None
    if s.design:
        if s.open_parts:
            return _SETTLED if waits == "parts" else "wait-for-parts"
        if s.had_parts:
            return _SETTLED if s.archive_open else "archive-design"
    return None if waits == "person" else "merged-entry-open"


def _lifted(record: Mapping[str, Any], s: Reading) -> str | None:
    """The lifted label, unless it answered an earlier question than the one the record now asks. On a record that
    adopted a standing decision, only a lift past the count the adoption read is its answer (TD-3029)."""
    asked = record.get("asked")
    adopted = (asked or {}).get("adopted")
    if adopted:
        return s.lifted if s.lifts > int(adopted.get("lifts") or 0) else None
    return None if asked and s.lifted_for != asked.get("nonce") else s.lifted


def off_flow(record: Mapping[str, Any]) -> str:
    """Reconcile's case for a record whose stage its flow no longer has (§4.9c, §4.9d *The flow pick and a switch*): one
    that has made no move enters again by the flow's way in, any other goes to the person."""
    return "re-enter" if not record.get("moves") else "stage-gone"


SwitchCase = Literal["merging", "waits", "stays", "re-enters", "to-person"]
SWITCH_CASES: dict[str, SwitchCase] = {"re-enter": "re-enters", "stage-gone": "to-person"}


def switch_case(record: Mapping[str, Any], stage_known: bool) -> SwitchCase:
    """What a team's switch does to one open record (§4.9d *The flow pick and a switch*), the preview's line and the
    reconcile's case alike: `stage_known` is `stage_read.flow_on`'s reading of it against the new flow, with the flow it
    was written under. A merge under way and a question to the person are left as they are."""
    waits = record.get("waits")
    if waits == "merging":
        return "merging"
    if waits == "person":
        return "waits"
    return "stays" if stage_known else SWITCH_CASES[off_flow(record)]


def checked(record: Mapping[str, Any], s: Reading) -> bool:
    """Whether the record's pull request merged and is one that leaves its entry open: the one its accepted
    `check-waits` or `build-waits` marked (§4.9c *A merge the person takes over*), or one a `work-pushed` left behind
    the person's last step (*A build may leave the person's last step*). By the home or by hand, whatever the record
    waited on."""
    pr = record.get("pr")
    marked = (record.get("check_waits"), record.get("build_waits"), record.get("last_step"))
    return bool(pr) and s.pr_state == "merged" and pr in marked


def _reconcile(record: Mapping[str, Any], s: Reading) -> str | None:  # noqa: C901 — TD-3724
    waits = record.get("waits")
    if waits == "merging" and s.merge_running:  # the home's own merge closes the record itself
        return _SETTLED
    if s.renumbered_to:
        return "renumbered"
    if s.entry == "archived":
        return "close"
    # **Back to design…** pressed since the record was written (§4.4b): it closes, and the entry enters by its way in
    if waits != "merging" and s.sent_backs > int(record.get("sent_back") or 0):
        if not s.back_aside:
            return "sent-back"
        if record.get("holder") or not record.get("set_aside_from"):
            return "sent-back-mark"
        return _SETTLED if s.build_live else "sent-back-aside"
    if checked(record, s):  # such a merge closes its record with the entry open, ahead of any intent
        return "check-merged"
    if intent := record.get("intent"):
        if s.gate and s.mark != intent.get("nonce"):  # a decision the home did not write: adopted, never asked over
            return "adopt-gate"
        if intent.get("refused") and s.landing_rests:  # a refused landing is tried again no sooner than an hour
            return _SETTLED
        return "land-intent"
    if record.get("set_aside_from"):  # ahead of every case below: nothing is offered or passed while it stands
        if s.pr_state == "merged" and record.get("pr"):
            return "unset-aside"
        return _SETTLED if s.build_live else "set-aside"
    settled = False
    # a design released to its parts by the person's Go on a gate it adopted names no merged pull request (TD-3029)
    parts_wait = waits == "parts" and s.design and not record.get("pr")
    if s.pr_state == "merged" or parts_wait:
        case = _merged(record, s)
        if case == _SETTLED:
            settled = True  # no later act takes it, but a later case of reconcile still may
        elif case:
            return case
    elif s.pr_state == "closed" and waits != "person":
        return "pr-closed"
    if waits == "merging":
        return "merging"
    if s.team_moved:
        return "team-moved"
    if waits != "person":
        if not s.stage_known:
            return off_flow(record)
        if not s.flow_current:
            return "rewrite-flow"
        if s.gate and waits is None:
            return "mark-waiting"
    elif not s.gate and _lifted(record, s) is None:
        return "gate-again"
    # its holder opened one: never another login's, nor a job's, which wait for their own end (§4.9e, TD-3150)
    if may_carry(record, s.work):
        return "found-pr"
    # a review with neither a branch nor a pull request would be offered nothing to read (§4.9c); one whose entry has
    # an open pull request not yet read waits, and one that holds `merged` is left
    bare = not (record.get("branch") or record.get("pr") or record.get("merged") or record.get("holder"))
    if s.at_review and bare and waits is None:
        return _SETTLED if s.work.state == "unread" else "nothing-to-review"
    return _SETTLED if settled else None


def _first_offer(s: Reading) -> Act | None:
    """An entry with no record, or a closed record of an entry reopened (§4.9c *Ways in*). A team over a Balance line
    takes no new entry (§4.9d *Holds new work*)."""
    if s.entry != "open" or not s.pickable or s.holds_new or s.work.state in ("wait", "unread"):
        return None
    return Act("offer", work=s.work) if s.may_start and s.within_size else None


def free_spent(record: Mapping[str, Any], cases: tuple[str, ...]) -> bool:
    """Whether the record's current stage has had its uncounted loss of one of `cases` already: a `lost` row of that
    case at or after its `entered_at`, which every move and every answer sets (§4.9c act 4)."""
    since = str(record.get("entered_at") or "")
    return any(
        isinstance(h, Mapping)
        and h.get("outcome") == "lost"
        and h.get("reason") in cases
        and str(h.get("at") or "") >= since
        for h in record.get("history") or []
    )


def never_took_spent(record: Mapping[str, Any]) -> bool:
    """Whether the record's current stage has had its uncounted start that never took already: a `never-took` loss
    row at or after its `entered_at` (§4.9c act 4, TD-2642)."""
    return free_spent(record, (NEVER_TOOK,))


def killed_spent(record: Mapping[str, Any]) -> bool:
    """Whether the record's current stage has had its uncounted kill already: a `killed` loss row at or after its
    `entered_at` (§4.9c act 4 *A kill counts no offer, once a stage*, TD-2819)."""
    return free_spent(record, (KILLED,))


def full_disk_spent(record: Mapping[str, Any]) -> bool:
    """Whether the record's current stage has had its uncounted full-disk loss already: a `full-disk` loss row at or
    after its `entered_at` (§4.9c act 4 *A full temporary disk holds the act*, TD-3461)."""
    return free_spent(record, (FULL_DISK,))


def _offer_again(record: Mapping[str, Any], holder: Holder, s: Reading) -> Act | None:
    if not s.may_start:
        return None
    if holder.ended_by_stop:
        return Act("offer-again", "stopped", counted=False)
    if holder.killed and holder.lost and not killed_spent(record):  # the machine ended it: no offer, once a stage
        return Act("offer-again", KILLED, counted=False)
    if holder.full_disk and not full_disk_spent(record):  # a full temporary disk stopped it: no offer, once a stage
        return Act("offer-again", FULL_DISK, counted=False)
    if holder.never_took and not never_took_spent(record):  # a start that never took spends no offer, once a stage
        return Act("offer-again", NEVER_TOOK, counted=False)
    if int(record.get("offers") or 0) >= SECOND_LOSS:
        return Act("offer-again", "to-person")
    if holder.lost or holder.silent:
        return Act("offer-again", "lost" if holder.lost else "silent")
    return Act("offer-again", NEVER_TOOK)  # stuck a second time in the stage: counted as any loss


def choose(record: Mapping[str, Any] | None, s: Reading) -> Act | None:
    """The one act this pass takes on `record` (None for an entry with no record yet), or None."""
    if record is None or record.get("closed_at"):
        return _first_offer(s)
    case = _reconcile(record, s)
    if case == _SETTLED:
        return None
    if case:
        return Act("reconcile", case)
    waits = record.get("waits")
    if waits == "person":
        return Act("answer") if _lifted(record, s) is not None else None
    holder = s.holder if record.get("holder") else None
    if holder is None and not record.get("holder") and waits is None:
        if s.entry_waits:
            return None
        if s.nothing_to_read:
            return Act("pass")
        return Act("offer") if s.may_start and s.within_size and not s.pr_theirs else None
    if holder is not None and (holder.lost or holder.silent or holder.ended_by_stop or holder.stuck):
        return None if s.pr_theirs else _offer_again(record, holder, s)
    return NUDGE if holder is not None and holder.nudge_due and s.may_start else None


NUDGE = Act("nudge")  # §4.9c act 4 *Nudged before it is replaced* (TD-3459): writes nothing, spends nothing


def cannot_nudge(h: Holder) -> Holder:
    """`h` read as one no line can reach: a node at another build answers so only when asked (§4.9c act 4, TD-3459)."""
    return replace(h, nudgeable=False, tried_for=None)


def closed_expired(record: Mapping[str, Any], now: datetime | None = None) -> bool:
    """Whether a closed record has been kept its thirty days and leaves the branch's head. One **Back to design…**
    closed with a `set_aside` stays until the entry's next offer takes that list over (§4.4b)."""
    if record.get("sent_back_closed") and record.get("set_aside"):
        return False
    at = instant(record.get("closed_at"))
    # kept where it cannot be read: one bad date must not stop the sweep of the others
    return at is not None and (now or datetime.now(UTC)) - at >= CLOSED_KEPT
