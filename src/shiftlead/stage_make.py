"""Making the acts that only write a stage record (design §4.9c *The home acts only where no session will*, TD-2051).

`make` takes what `stage_acts.choose` named and writes it, with the store's lock held from the record's read to its
write. The record is read again under that lock and the choice made again, so an `ao stage end` that landed after the
home's reading is never overwritten: the act is simply not made, and the next pass reads afresh.

It makes reconcile's cases that start no session (`close`, `renumbered`, `land-intent`, `adopt-gate`, `wait-for-parts`,
`mark-waiting`, `rewrite-flow`, `found-pr`, `re-enter`, `nothing-to-review`, `archive-design`, `team-moved`) and those
that put a question to the person (`merged-entry-open`, `pr-closed`, `stage-gone`, `gate-again`), a live check's merge
closing its record with the entry open (`check-merged`, TD-2120), the person's answer (an archive answer landing its own
pull request, a lift on a record whose pull request has since merged applied to nothing and said on the Log), the
pass, and the record's half of offering again (the
holder cleared, the offer counted, or a second loss sent to the person). `offer` makes act 5: it starts the session,
takes its claim and writes the record.
`sweep_closed` moves a closed record to its closed copy after its thirty days. The `merging` case is
`stage_merge.run`'s, whose gate and merge run outside the lock; *Try the merge again* is this module's answer. Every
other case returns `Made(False, …)` and writes nothing. A write that takes a record from its holder names that session
in `Made.end`, for the caller to end outside the lock. Nothing calls this yet.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from sessionorc import board, entryid, reports, workorders
from shiftlead import flow3, stage_job
from shiftlead.stage_acts import Act, Reading, choose, closed_expired
from shiftlead.stage_end import (
    ARCHIVE,
    ForgeFacts,
    Refused,
    _apply,
    _read_verdict,
    _stage_or_none,
    aside_stages,
    destination,
    set_aside_mark,
    sets_aside,
)
from shiftlead.stage_start import CHECK_WAITS, NoRoom, NotStarted, Work
from shiftlead.stage_waits import BUILD_WAITS
from shiftlead.stage_work import Aside, aside_work
from shiftlead.stagerecord import (
    ANY,
    HOME,
    HOME_ROWS,
    StageStore,
    StateMoved,
    _now,
    answer_move,
    answer_words,
    asked_from,
    bare,
    new_record,
    question_parts,
    run_of,
    with_closing,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Made:
    made: bool
    why: str = ""
    end: str | None = None  # the session this write took the record from
    moved: bool = False  # the write found the state branch moved (`StateMoved`): nothing written, chosen again
    # the start was held for want of room on its host (§4.9 *Room on a host*, TD-2512): the refusal's `room`, nothing
    # written, no refusal of the act; the next pass offers it again
    room: dict[str, Any] | None = None
    claim_refused: str = ""  # an offer's new session's claim was refused, in the home's words (§4.9c act 5, TD-4130)


MOVED = "the state branch moved under the offer; nothing was written, and it is chosen again"


Run = dict[str, Any] | None  # the held holder's `run`, built once by `make` (§4.9c *Every holder the home ends*)


def _ended(record: dict[str, Any], case: str, run: Run) -> None:
    """A write that clears a holder and makes no row of its own leaves an `ended` row carrying that holder's `run`
    (§4.9c); with no holder held there is nothing ended, and no row."""
    if run is not None:
        key = record["stage"]
        row = {"from": key, "to": key, "outcome": "ended", "by": HOME, "reason": case, "run": run, "at": _now()}
        record.setdefault("history", []).append(row)


def _close(store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], *, run: Run = None) -> Made:
    _ended(record, "close", run)
    record.update(closed_at=_now(), holder=None, waits=None, intent=None, asked=None)
    store.put_entry(record, "closed: the entry is archived", again=True)
    return Made(True)


SENT_BACK = "the person sent it back to design"


def _close_sent_back(record: dict[str, Any]) -> None:
    """The fields of the record **Back to design…** closes (§4.4b): `sent_back_closed` says the entry's next record
    takes over its `set_aside`, which no other closed record hands on."""
    record.pop("set_aside_from", None)
    record.update(closed_at=_now(), holder=None, waits=None, intent=None, asked=None, sent_back_closed=True)


def _sent_back(
    store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    _ended(record, "sent-back", run)
    _close_sent_back(record)
    store.put_entry(record, "closed: the entry went back to design", again=True)
    return Made(True)


def _sent_back_mark(
    store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    """**Back to design…** on a record whose build's work is set aside first (§4.9c *A design begun after a build
    starts clean*): the holder is let go, so its session is ended, and the record is marked for the close. A mark a
    move already wrote stands, with the numbers it closed."""
    _ended(record, "sent-back", run)
    record["holder"] = None
    record.setdefault("set_aside_from", set_aside_mark(str(record["stage"]), SENT_BACK))
    store.put_entry(record, "sent back to design: its build is set aside first", again=True)
    return Made(True)


def _renumbered(
    store: StageStore, record: dict[str, Any], s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    old, new = str(record["id"]), str(s.renumbered_to)
    if store.entry(new) is not None:
        return Made(False, f"{new} already has a record")
    record["id"] = new
    store.move_entry(record, old, f"renumbered from {old}", again=True)
    return Made(True)


def _land_intent(
    store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    """The intent's question landed on the entry. A landing refused because the question cannot be put on the entry as
    it stands (`board.QuestionRefused`) keeps the intent and writes the refusal on it once, with one warning and no
    traceback; the same words again write and log nothing (§4.9c *A refused landing is said once*, TD-3029). Any other
    failure is raised to the pass as before, writing nothing on the intent."""
    tid = str(record["id"])
    try:
        store.land_intent(tid)
    except board.QuestionRefused as e:
        words = str(e)
        intent = record.get("intent") or {}
        if (intent.get("refused") or {}).get("why") != words:
            intent["refused"] = {"why": words, "at": _now()}
            record["intent"] = intent
            store.put_entry(record, f"the question could not be asked: {words}", again=True)
            log.warning("%s: the question to the person could not be asked: %s", tid, words)
        return Made(False, words)
    return Made(True)


def _adopt_gate(
    store: StageStore, record: dict[str, Any], s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    """The entry already waits on the intent's person's decision, which the home did not write: the record adopts it
    in one write, its answer map and `asked` the intent's, and `asked.adopted` naming the gate and the count of its
    lifts the Log holds now. No ledger write, no pull request, no board item (§4.9c *A decision already standing is
    adopted, never asked over*, TD-3029)."""
    intent = record["intent"]
    gate = f"decision ({intent.get('person')})"
    answers, asked = asked_from(intent)
    record.update(
        intent=None, waits="person", answers=answers, asked={**asked, "adopted": {"gate": gate, "lifts": s.lifts}}
    )
    store.put_entry(record, f"waits on the person: adopts the standing {gate}", again=True)
    log.info("%s: adopted the standing %s in place of asking again", record["id"], gate)
    return Made(True)


def _wait_for_parts(
    store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    _ended(record, "wait-for-parts", run)
    record.update(waits="parts", holder=None)
    store.put_entry(record, "merged: waits for its parts", again=True)
    return Made(True)


def _mark_waiting(
    store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    record["waits"] = "person"
    store.put_entry(record, "carries the home's gate: waits on the person", again=True)
    return Made(True)


def _found_pr(store: StageStore, record: dict[str, Any], s: Reading, _doc: dict[str, Any], *, run: Run = None) -> Made:
    """The entry's open pull request, found by its head branch, is written on a record that names none, so it is kept
    across a loss and named to the next session (§4.9c *At the first work pushed*, TD-2643). Holder and stage stand."""
    row = s.work.pr
    if row is None or not isinstance(row.get("number"), int):
        return Made(False, "no pull request was found")
    record.update(branch=row.get("branch"), pr=row["number"])
    store.put_entry(record, f"its pull request #{row['number']} found on {row.get('branch')}", again=True)
    return Made(True)


def _rewrite_flow(
    store: StageStore, record: dict[str, Any], _s: Reading, doc: dict[str, Any], *, run: Run = None
) -> Made:
    """The record moves to the team's copy of its flow: its stage and holder stand, and the counts of moves the new
    flow lacks are dropped."""
    name = doc.get("name")
    if not name:
        return Made(False, "the flow has no name")
    kept: dict[str, Any] = {}
    for count, n in (record.get("counts") or {}).items():
        key, _, outcome = str(count).rpartition(":")
        stage = _stage_or_none(doc, key)
        if stage is not None and (outcome in stage or outcome == "refused"):  # a refused merge's count is its own
            kept[count] = n
    record.update(flow=name, counts=kept)
    store.put_entry(record, f"rewritten to flow {name}", again=True)
    return Made(True)


def _re_enter(store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], *, run: Run = None) -> Made:
    """A record that has made no move, whose stage its flow lacks: it enters again by the way in for its kind, keeping
    its branch and pull request."""
    to, name = flow3.way_in(doc, s.design), doc.get("name")
    if to is None or not name:
        return Made(False, "the flow has no stage that takes this entry")
    row = {
        "from": record["stage"],
        "outcome": "re-enter",
        "reason": "its stage left the flow",
        "by": "home",
        "to": to,
        "head": None,
        "at": _now(),
    }
    record.setdefault("history", []).append({**row, "run": run} if run is not None else row)
    record.update(flow=name, stage=to, holder=None, offers=0, entered_at=_now(), answer=None)
    store.put_entry(record, f"re-entered at {to}", again=True)
    return Made(True)


NOTHING_TO_REVIEW = "its review stage has no pull request to read"


def _nothing_to_review(
    store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], *, run: Run = None
) -> Made:
    """A record at a review stage that names no branch and no pull request goes to the way in for its entry's `Kind:`,
    the person's words kept; the row counts toward no limit (§4.9c *An end that hands nothing over …*)."""
    to = flow3.way_in(doc, s.design)
    if to is None or to == record["stage"]:
        return Made(False, "the flow has no other stage that takes this entry")
    if sets_aside(record, doc, to, design=s.design, live_check=s.live_check):
        record["set_aside_from"] = set_aside_mark(str(record["stage"]), NOTHING_TO_REVIEW)
    row = {"from": record["stage"], "outcome": "no-pull-request", "reason": NOTHING_TO_REVIEW, "by": HOME, "to": to}
    record.setdefault("history", []).append({**row, "head": None, "at": _now()})
    record.update(stage=to, offers=0, entered_at=_now())
    store.put_entry(record, f"nothing to review: to {to}", again=True)
    return Made(True)


def _archive_design(
    store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], *, run: Run = None
) -> Made:
    """A design entry left open after its last part merged: the home archives it in a pull request of its own, and the
    record closes when the ledger reads it archived (§4.9c *Who archives the entry*)."""
    try:
        store.archive(str(record["id"]), "its last part merged")
    except board.Refused as e:  # the record stands, so the next pass tries again
        return Made(False, f"the entry could not be archived: {e}")
    return Made(True)


def _team_moved(
    store: StageStore, record: dict[str, Any], s: Reading, _doc: dict[str, Any], person: str, *, run: Run = None
) -> Made:
    """An entry whose `Team:` line now names another team: its record closes here, keeping the branch and open pull
    request for the new team's first record. One that waits on a question this record asked has that question cleared
    first, in the order of a move to the person: the intent on the record, the pull request, and the close only once
    that has merged. A refusal leaves the record, so the next pass tries again; a gate the record did not ask stands."""
    nonce = (record.get("asked") or {}).get("nonce") if record.get("waits") == "person" else None
    if nonce:
        if record.get("clearing") != nonce:
            record["clearing"] = nonce
            store.put_entry(record, "moved to another team: its question is to be cleared")
        try:
            store.clear_question(str(record["id"]), person, str(nonce))
        except board.Refused as e:
            return Made(False, f"the question could not be cleared: {e}")
    pushed = s.pr_state not in ("merged", "closed") and (record.get("branch") or record.get("pr"))
    carried = {"branch": record.get("branch"), "pr": record.get("pr")} if pushed else None
    _ended(record, "team-moved", run)
    record.update(closed_at=_now(), holder=None, waits=None, intent=None, asked=None, clearing=None, carried=carried)
    store.put_entry(record, "closed: its entry moved to another team")
    return Made(True)


CHECKED_WHY = "its entry waits behind the blocker its live check merged"
WAITED_WHY = "its entry waits behind the blocker its build merged"
STEP_WHY = "its entry waits on the person's last step"


def _check_merged(
    store: StageStore, record: dict[str, Any], _s: Reading, _doc: dict[str, Any], person: str, *, run: Run = None
) -> Made:
    """A live check's `check-waits` or a build's `build-waits` merged, or a build's pull request that left its entry
    behind the person's last step: the record closes with the entry open, writing no `carried`, so what comes next
    starts a fresh branch (§4.9c *A live check under a flow*, *A build may leave the person's last step*). A question
    this record
    asked, landed or still an intent, is cleared first in the team move's order: the record marked `clearing`, the
    pull request, then the close. `clear_question` touches only a gate whose nonce the entry's Log names, so an intent
    that never landed clears nothing, and a `decision` the check's own pull request wrote stands."""
    nonce = (
        record.get("clearing") or (record.get("asked") or {}).get("nonce") or (record.get("intent") or {}).get("nonce")
    )
    step = record.get("last_step") == record.get("pr")
    waited = record.get("build_waits") == record.get("pr")
    why = STEP_WHY if step else WAITED_WHY if waited else CHECKED_WHY
    if nonce:
        if record.get("clearing") != nonce:
            record["clearing"] = nonce
            store.put_entry(record, "its pull request merged: its question is to be cleared", again=True)
        try:
            store.clear_question(str(record["id"]), person, str(nonce), why)
        except board.Refused as e:
            return Made(False, f"the question could not be cleared: {e}")
    _ended(record, "step-merged" if step else "wait-merged" if waited else "check-merged", run)
    record.update(
        closed_at=_now(), holder=None, waits=None, intent=None, asked=None, clearing=None, carried=None, merging=None
    )
    store.put_entry(
        record,
        "closed: merged, the entry waits on the person's last step"
        if step
        else "closed: its wait merged, the entry waits behind its blocker"
        if waited
        else "closed: its live check merged, the entry waits behind its blocker",
        again=True,
    )
    return Made(True)


def _knew_merge(record: dict[str, Any]) -> bool:
    """Whether the question the record waits on was put knowing its pull request had merged."""
    return bool((record.get("asked") or {}).get("after_merge") or record.get("gate_after_merge"))


def _ask(
    store: StageStore,
    record: dict[str, Any],
    s: Reading,
    person: str,
    ask: str,
    context: str,
    answers: dict[str, Any],
    case: str,
    run: Run,
    doc: Mapping[str, Any],
) -> Made:
    """A move to the person, as its intent, with its `ask` row (reason `case`, the cleared holder's `run` where there
    is one) in the intent's commit. An entry already carrying the gate is not asked a second time: it writes no `ask`
    row, only an `ended` row for a holder it clears (§4.9c *A question the home asks is a row*). A second loss passes
    no `run`, its `lost` row carrying it; a merge gate's question none, a `merging` record holding no holder. The home
    wrote it: its parts are the fallback's, `context` the case's own facts (§4.9c *The fallback*)."""
    if s.gate:
        _ended(record, case, run)
    else:
        row = {"from": record["stage"], "to": "person", "outcome": "ask", "by": HOME, "reason": case, "at": _now()}
        record.setdefault("history", []).append({**row, "run": run} if run is not None else row)
    record.update(holder=None, waits="person" if s.gate else None, gate_after_merge=s.gate and s.pr_state == "merged")
    if s.gate:  # a gate this record did not ask: no earlier question's map or mark applies to its answer
        record.update(answers=None, asked=None)
        store.put_entry(record, "carries the home's gate: waits on the person", again=True)
    else:
        store.record_intent(
            str(record["id"]),
            person,
            ask,
            context,
            with_closing(
                answers,
                record.get("pr"),
                s.pr_state,
                aside=aside_stages(record, doc, design=s.design, live_check=s.live_check),
                stopped=str((record.get("blocked") or {}).get("to") or "") or None,
            ),
            blocked=record.get("blocked"),
            base=record,
            after_merge=s.pr_state == "merged",
            parts=store.fallback(record, context, head=s.head),
        )
    return Made(True)


def _to_stages(doc: dict[str, Any]) -> dict[str, Any]:
    """The flow's stages as the answers to a question about where the entry goes."""
    stages = [st for st in doc.get("stages") or [] if isinstance(st, dict)]
    return {f"{st['name']} — a session takes it to this stage": flow3.key_of(st["name"]) for st in stages}


def _merged_open(
    store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str, *, run: Run = None
) -> Made:
    ask = "Its pull request merged but the entry is still open, what next?"
    context = f"Pull request {record.get('pr')} merged and did not archive this entry."
    return _ask(store, record, s, person, ask, context, {ARCHIVE: {"archive": True}}, "merged-entry-open", run, doc)


def _back(record: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    """The answer that starts the record's stage again, or the flow's stages where it has left the flow."""
    key = str(record["stage"])
    stage = _stage_or_none(doc, key)
    return {f"Back to {stage['name']} — a session starts this stage again": key} if stage else _to_stages(doc)


def _pr_closed(
    store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str, *, run: Run = None
) -> Made:
    ask = "Its pull request was closed without merging, what next?"
    context = f"Pull request {record.get('pr')} was closed unmerged."
    return _ask(store, record, s, person, ask, context, _back(record, doc), "pr-closed", run, doc)


def _stage_gone(
    store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str, *, run: Run = None
) -> Made:
    ask = "The stage this entry was in has left its flow, which stage next?"
    context = f"The flow no longer has the stage {record['stage']}."
    return _ask(store, record, s, person, ask, context, _to_stages(doc), "stage-gone", run, doc)


def _gate_again(
    store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str, *, run: Run = None
) -> Made:
    """The gate and its item are gone with no answer: the same question again, under a new mark. Its question already
    has its `ask` row, so it writes none (§4.9c). One set again in place of a decision the record adopted is `kept`,
    put knowing its pull request merged where it has, so its wait stays the gate's (TD-3029). Its parts are put back
    unchanged; a question asked before they were kept has the fallback's (TD-3412)."""
    asked = record.get("asked") or {}
    kept = bool(asked.get("adopted") or asked.get("kept"))
    ask = asked.get("ask") or "This entry was waiting on you and its question is gone, what next?"
    context = asked.get("context") or "The entry's decision was removed with no answer recorded."
    answers = asked.get("answers") or _to_stages(doc)
    store.record_intent(
        str(record["id"]),
        person,
        ask,
        context,
        answers,
        blocked=record.get("blocked"),
        base=record,
        # the same question: a merge since it was asked still moved it on, but for an adopted wait, which is the gate's
        after_merge=(kept and s.pr_state == "merged") or _knew_merge(record),
        kept=kept,
        parts=question_parts(asked, record) if asked else None,
    )
    return Made(True)


_ASKS: dict[str, Callable[..., Made]] = {
    "merged-entry-open": _merged_open,
    "pr-closed": _pr_closed,
    "stage-gone": _stage_gone,
    "gate-again": _gate_again,
    "team-moved": _team_moved,
    "check-merged": _check_merged,
}

_RECONCILE: dict[str, Callable[..., Made]] = {
    "close": _close,
    "sent-back": _sent_back,
    "sent-back-mark": _sent_back_mark,
    "renumbered": _renumbered,
    "land-intent": _land_intent,
    "adopt-gate": _adopt_gate,
    "wait-for-parts": _wait_for_parts,
    "mark-waiting": _mark_waiting,
    "rewrite-flow": _rewrite_flow,
    "found-pr": _found_pr,
    "re-enter": _re_enter,
    "nothing-to-review": _nothing_to_review,
    "archive-design": _archive_design,
}


def _merge_again(store: StageStore, record: dict[str, Any], words: str, over: Sequence[str]) -> Made:
    """*Try the merge again*: the record is `merging` at the head its verdict read, and the gate runs afresh."""
    merging = record.get("merging") or {}
    if not merging.get("head"):
        return Made(False, "the record holds no merge to try again")
    fresh = {k: v for k, v in merging.items() if k != "unread_since"}
    record.update(
        waits="merging",
        merging=fresh,
        answers=None,
        asked=None,
        blocked=None,
        answer=words,
        answer_over=list(over),
        gate_after_merge=False,
    )
    store.put_entry(record, "the person's answer: try the merge again", again=True)
    return Made(True)


def _unapplied(store: StageStore, record: dict[str, Any], label: str) -> Made:
    """A lift on a record that has moved on: its pull request merged after the question was asked. The Log says so
    first, and only then does the record stop waiting, so a crash between them repeats no line and loses none. The next
    pass reconciles the merge, closing the record or asking about the entry still open."""
    mark = str((record.get("asked") or {}).get("nonce") or "none")
    try:
        store.note_unapplied(str(record["id"]), label, mark)
    except board.Refused as e:  # the record still waits, so the next pass tries again
        return Made(False, f"the entry's Log could not be written: {e}")
    record.update(waits=None, answers=None, asked=None, blocked=None, merging=None, gate_after_merge=False)
    store.put_entry(record, "the person's answer: applied to nothing, its pull request merged", again=True)
    return Made(True)


def _answer(store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str, run: Run) -> Made:
    """The person's lifted label, mapped to a move by the record's answer map (act 2), the words kept its label with
    what it leads to. An answer in the person's own words at a limit or the cap takes the stopped move, and any answer
    there that moves the entry, one naming a stage included, starts that move's count and the cap's again.
    The move is not counted. `run` is the holder's that `_mark_waiting` kept, None where the question cleared it: an
    answer that moves the stage, or asks again, is the write that ends it and its row carries it (§4.9c)."""
    label = str(s.lifted)
    if (record.get("asked") or {}).get("adopted"):
        return _adopted_answer(store, record, s, doc, person, run)
    if s.pr_state == "merged" and not _knew_merge(record):
        return _unapplied(store, record, label)
    move, words = answer_move(record.get("answers") or {}, label)
    return _move(store, record, s, doc, person, run, label, move, answer_words(record, words))


def _adopted_answer(
    store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str, run: Run
) -> Made:
    """The answer to a standing decision the record adopted, which its answer map does not hold and which is applied
    whether or not the pull request merged since (§4.9c *A decision already standing is adopted*, TD-3029). A Go on a
    design with open parts sends it to wait for them, the label kept as an `answer` row; one on a design whose parts are
    all archived archives it, the record left as it was until the ledger reads it so. Every other label, and a Go on an
    entry that is not a design or on a design with no parts at all, is words for the stage that asked."""
    label = str(s.lifted)
    if s.go and s.design and s.open_parts:
        key = record["stage"]
        row = {"from": key, "outcome": "answer", "reason": label, "by": person, "to": key, "head": None}
        record.setdefault("history", []).append({**row, "at": _now(), **({"run": run} if run is not None else {})})
        record.update(
            answers=None,
            asked=None,
            blocked=None,
            answer=label,
            answer_over=[],
            waits="parts",
            holder=None,
            gate_after_merge=False,
        )
        store.put_entry(record, "the person's answer: Go, waits for its parts", again=True)
        return Made(True)
    if s.go and s.design and s.had_parts:
        try:
            store.archive(str(record["id"]), f"the person's answer: {label}")
        except board.Refused as e:  # the record still waits, so the next pass tries again
            return Made(False, f"the entry could not be archived: {e}")
        return Made(True)  # the record closes when the ledger reads the entry archived
    return _move(store, record, s, doc, person, run, label, None, label)


def _close_pr(store: StageStore, record: Mapping[str, Any], words: str) -> str | None:
    """Close the record's open pull request before its entry is archived, with a comment naming the entry and the
    answer, its branch deleted on the forge (§4.9c *An answer that archives closes the entry's open pull request
    first*): None, or why it could not be."""
    said = f"{record['id']} is archived by the person's answer, so this pull request is closed unmerged: {words}"
    try:
        ForgeFacts(store.root).close_pull_request(int(record["pr"]), said, str(record.get("branch") or ""))
    except Refused as e:
        return str(e)
    return None


def _archiving(record: Mapping[str, Any], s: Reading) -> str | None:
    """The person's words where their lifted answer archives the entry, else None: `_answer`'s own order, so an answer
    that moves nothing (a standing decision's, or one its pull request's merge overtook) is none."""
    if (record.get("asked") or {}).get("adopted") or (s.pr_state == "merged" and not _knew_merge(dict(record))):
        return None
    move, words = answer_move(record.get("answers") or {}, str(s.lifted))
    return answer_words(dict(record), words) if isinstance(move, dict) and move.get("archive") else None


def _carried(forge: ForgeFacts, record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the closed pull requests of an entry the person's answer archives had filed, a row `{pr, head, files}` each
    (§4.9c *What that pull request filed is carried by a job*): the record's own where it reads closed unmerged, then
    each set aside that filed any. None where the record's own merged, since that one carried them. `Refused` where
    the forge did not say."""
    tid, own = str(record["id"]), record.get("pr")
    rows: list[dict[str, Any]] = []
    if isinstance(own, int):
        pr = forge.pull_request(None, own)
        if pr is None:
            raise Refused(f"pull request #{own} could not be read: try again")
        if pr.state == "MERGED":
            return []
        if pr.state != "CLOSED":
            raise Refused(f"pull request #{own} is still {pr.state.lower()}: try again")
        if files := _filed(forge, tid, own):
            rows.append({"pr": own, "head": pr.head, "files": files})
    for x in record.get("set_aside") or []:
        if isinstance(x, Mapping) and x.get("filed") and x.get("pr") != own:
            rows.append({"pr": x["pr"], "head": x.get("head"), "files": list(x["filed"])})
    return rows


def _write_carry(store: StageStore, record: Mapping[str, Any], rows: list[dict[str, Any]]) -> str | None:
    """Write the `carry` job of `rows`, in one commit: None, or why it must wait. One already there for the same pull
    requests at the same heads, open or closed, is left as it is, so a later pass starts no second job."""
    found = store.job(f"pr-{rows[0]['pr']}")
    if found is not None and stage_job.same_carry(found, rows):
        return None
    if found is not None and not found.get("closed_at"):
        return f"the job pr-{rows[0]['pr']} of its closed pull request has not closed yet"
    job = stage_job.carry_job(rows, str(record.get("team") or ""), str(record["id"]), _now())
    store.put_job(job, "what its closed pull requests filed is to be carried", again=True)
    return None


def _archive_on_answer(store: StageStore, tid: str, read: Mapping[str, Any], s: Reading, words: str) -> Made:
    """The person's answer that archives the entry: its open pull request closed, what its closed ones filed handed to
    a `carry` job, then the archive (§4.9c). **The repo's lock is not held over the calls to the forge**, as in
    `set_aside`: the job and the archive are written only while the record reads as `read`."""
    if s.pr_state == "open" and read.get("pr") and (why := _close_pr(store, read, words)):
        return Made(False, f"its open pull request could not be closed, so nothing was archived: {why}")
    rows: list[dict[str, Any]] = []
    if s.pr_state != "merged":  # merged: that pull request carried what was filed
        try:
            rows = _carried(ForgeFacts(store.root), read)
        except Refused as e:
            return Made(False, f"what its closed pull request filed could not be read, so nothing was archived: {e}")
    with store.locked():
        record = store.entry(tid)
        if record != read:
            return Made(False, "the record moved since it was read")
        if rows and (why := _write_carry(store, record, rows)):
            return Made(False, f"nothing was archived: {why}")
        try:
            store.archive(tid, f"the person's answer: {words}")
        except board.Refused as e:  # the record still waits, so the next pass tries again
            return Made(False, f"the entry could not be archived: {e}")
    return Made(True)  # the record closes when the ledger reads the entry archived


def _own_words_move(record: Mapping[str, Any], move: Any, stopped: Any, waited: bool) -> Any:
    """`move`, or for words of the person's own (None) where one was stopped: that one, but for a stopped wait, which
    goes back to the build, since it may be on its way to a merge that no session reads words at (§4.9c)."""
    if move is not None or not stopped:
        return move
    return str(record["stage"]) if waited else {"blocked": True}


def _move(
    store: StageStore,
    record: dict[str, Any],
    s: Reading,
    doc: dict[str, Any],
    person: str,
    run: Run,
    label: str,
    move: Any,
    words: str,
) -> Made:
    """The move an answer makes: `move` from the answer map (None: *Something else*, back to the stage that asked, or
    the blocked move where `blocked` is set), with the person's `words` kept for the next session. An offered answer
    writes on the record `answer_over`, the entries that block it now, which hold no later offer; any other writes it
    empty (§4.9c *An answer the question offered goes past the entries that blocked it then*)."""
    over = list(s.behind) if move is not None else []
    if isinstance(move, dict) and move.get("merge"):
        return _merge_again(store, record, words, over)
    blocked = record.get("blocked") or {}
    stopped = blocked.get("to")
    waited = str(blocked.get("count") or "").rpartition(":")[2] in (BUILD_WAITS, CHECK_WAITS)
    move = _own_words_move(record, move, stopped, waited)
    if isinstance(move, dict):
        if not move.get("blocked") or not stopped:
            return Made(False, f"the answer {label!r} is a later slice's move")
        to = str(stopped)
    else:
        to = str(record["stage"]) if move is None else str(move)
    if to == "merge" and waited and isinstance(move, dict):
        return _merge_wait(store, record, s, person, run, words, over, blocked)
    if to in flow3.FIXED:
        return Made(False, f"the answer {label!r} goes to {to}, which is a later slice's move")
    if _stage_or_none(doc, to) is None:
        ask = "The stage that answer names has left the flow, which stage next?"
        context = f"The answer {label} goes to {to}."
        return _ask(store, record, s, person, ask, context, _to_stages(doc), "answer-stage-gone", run, doc)
    if stopped:  # a question at a limit or the cap: any answer that moves the entry restarts its counts (*Limits*)
        record.setdefault("counts", {}).pop(blocked.get("count"), None)
        record["moves"] = 0
    aside = sets_aside(record, doc, to, design=s.design, live_check=s.live_check)
    if aside:  # the mark, before the row the walk back through the history would read
        record["set_aside_from"] = set_aside_mark(str(record["stage"]), words)
    row = {"from": record["stage"], "outcome": "answer", "reason": words, "by": person, "to": to, "head": None}
    record.setdefault("history", []).append({**row, "at": _now(), **({"run": run} if run is not None else {})})
    record.update(
        stage=to,
        holder=None,
        waits=None,
        answers=None,
        asked=None,
        blocked=None,
        answer=words,
        answer_over=over,
        merging=None,
        offers=0,
        entered_at=_now(),
        gate_after_merge=False,
    )
    # that pull request is over: the stage starts from a fresh one. One closed by hand is kept on a marked record,
    # whose act needs its number
    if s.pr_state == "merged" or (s.pr_state == "closed" and not aside):
        record.update(branch=None, pr=None)
    store.put_entry(record, f"the person's answer: to {to}", again=True)
    return Made(True)


def _merge_wait(
    store: StageStore,
    record: dict[str, Any],
    s: Reading,
    person: str,
    run: Run,
    words: str,
    over: Sequence[str],
    blocked: Mapping[str, Any],
) -> Made:
    """*Carry on* at a wait the count stopped on its way to a merge: the record is `merging` at the head the session
    ended with, the cap's count started again."""
    head = blocked.get("head") or s.head
    if not head:
        return Made(False, "the pull request's head was not read")
    key = str(record["stage"])
    record.setdefault("counts", {}).pop(blocked.get("count"), None)
    record["moves"] = 0
    row = {"from": key, "outcome": "answer", "reason": words, "by": person, "to": "merge", "head": head}
    record.setdefault("history", []).append({**row, "at": _now(), **({"run": run} if run is not None else {})})
    record.update(holder=None, answers=None, asked=None, blocked=None, answer=words, gate_after_merge=False)
    outcome = str(blocked.get("count") or "").rpartition(":")[2]
    record.update(waits="merging", merging={"head": head, "stage": key, "outcome": outcome}, answer_over=list(over))
    store.put_entry(record, "the person's answer: the wait is merged", again=True)
    return Made(True)


def _pass(store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str) -> Made:
    """An `only-when` stage with nothing to read counts as `ship` at its head: it writes `{head, passed}` and posts
    no review (§4.9c)."""
    key = str(record["stage"])
    stage = _stage_or_none(doc, key)
    if stage is None or not stage.get("only-when"):
        return Made(False, f"{key} is not an only-when stage of the flow")
    where = destination(stage, "ship")
    if where["to"] == "merge" and not s.head:
        return Made(False, "the pull request's head was not read")
    record.setdefault("verdicts", {})[key] = {"head": s.head, "passed": True}
    _apply(
        store,
        record,
        doc,
        stage,
        key,
        "ship",
        "passed: nothing for this stage to read",
        where,
        s.head,
        person,
        "home",
        live_check=s.live_check,
        design=s.design,
    )
    return Made(True)


def open_pr(record: Mapping[str, Any], state: str | None) -> int | None:
    """The record's pull request, where it holds one not read as merged or closed (§4.9c *A second loss names the pull
    request*, TD-3459): `state` is its state as the pass read it."""
    pr = record.get("pr")
    return pr if isinstance(pr, int) and not isinstance(pr, bool) and state not in ("merged", "closed") else None


def pr_open(pr: int) -> str:
    """The sentence a second loss's question says of an open pull request, so the person sees the work is not lost."""
    return f"Its pull request #{pr} is open."


def _offer_again(
    store: StageStore,
    record: dict[str, Any],
    act: Act,
    s: Reading,
    doc: dict[str, Any],
    person: str,
    run: dict[str, Any] | None,
) -> Made:
    """Act 4's write. A second loss goes to the person; any other clears the holder, and a loss that happened while
    the team ran counts the offer the next pass makes. A holder ended by a Stop or a hold leaves the count as it is.
    Each writes a `lost` row carrying the lost holder's `run`, in the commit that clears it (§4.9c)."""
    key = record["stage"]
    lost = {"from": key, "to": key, "outcome": "lost", "by": "home", "reason": act.case, "run": run, "at": _now()}
    record.setdefault("history", []).append(lost)
    if act.case == "to-person":
        ask = "Two sessions in a row were lost on this entry, what next?"
        context = f"The sessions holding it in the stage {record['stage']} ended or went silent twice."
        if pr := open_pr(record, s.pr_state):  # the work is not lost (§4.9c *A second loss names the pull request*)
            context += f" {pr_open(pr)}"
        return _ask(store, record, s, person, ask, context, _back(record, doc), "to-person", None, doc)
    record["holder"] = None
    if act.counted:
        record["offers"] = int(record.get("offers") or 0) + 1
    store.put_entry(record, f"offered again: {act.case}", again=True)
    return Made(True)


def make(
    store: StageStore,
    tid: str,
    act: Act,
    s: Reading,
    doc: dict[str, Any],
    person: str,
    *,
    session: Mapping[str, Any] | None = None,
    spent: Callable[[str], Any] | None = None,
) -> Made:
    """Write `act` on `tid`'s record, if a fresh read under the lock still chooses it. `session` is the holder's
    session record's fields (`stagerecord.session_fields`, None where it is forgotten) and `spent` reads a session id's
    `models` sums, from which the held holder's `run` is built once, before the case writes it (§4.9c)."""
    with store.locked():
        record = store.entry(tid)
        if record is None:
            return Made(False, f"{tid} has no stage record")
        if choose(record, s) != act:
            return Made(False, "the record moved since it was read")
        archiving = _archiving(record, s) if act.name == "answer" else None
        held = None if archiving is not None else record.get("holder")
        run = run_of(record, held, session, _spent_now(spent, held, tid)) if held else None
        if archiving is not None:
            got = None  # made below: its calls to the forge are made with the lock let go
        elif act.name == "answer":
            got = _answer(store, record, s, doc, person, run)
        elif act.name == "pass":
            got = _pass(store, record, s, doc, person)
        elif act.name == "offer-again":
            got = _offer_again(store, record, act, s, doc, person, run)
        elif act.name == "reconcile" and act.case in _ASKS:
            got = _ASKS[act.case](store, record, s, doc, person, run=run)
        elif act.name == "reconcile" and act.case in _RECONCILE:
            got = _RECONCILE[act.case](store, record, s, doc, run=run)
        else:
            return Made(False, f"{act.name} {act.case} is a later slice's")
        if got is not None:
            return replace(got, end=held) if got.made and held and not record.get("holder") else got
        read = deepcopy(record)
    return _archive_on_answer(store, tid, read, s, str(archiving))


def _came(record: dict[str, Any], key: str) -> tuple[str | None, str | None]:
    """What a fresh session at `key` is told of how the entry got there: the reason of the last move the history
    records, where that move was into `key` (a refused merge names its failing row), and the person's own words. Where
    the person's answer made that move, the reason is the one of the move before it, which raised their question."""
    steps = [h for h in record.get("history") or [] if isinstance(h, dict) and h.get("outcome") not in HOME_ROWS]
    words = record.get("answer")
    answer = str(words).strip() if isinstance(words, str) and words.strip() else None
    if not steps or steps[-1].get("to") != key:
        return None, answer
    last = steps[-1]
    if last.get("outcome") == "answer":  # the move that raised the question went to the person; a question with no
        if len(steps) < 2 or steps[-2].get("to") != "person":  # such step (a stage gone) tells no reason
            return None, answer
        last = steps[-2]
    why = str(last.get("reason") or "").strip()
    return (f"{why} (`{last.get('outcome')}` at `{last.get('from')}`)" if why else None), answer


# reconcile's cases that ask the forge, made with the lock let go
SET_ASIDE = ("set-aside", "unset-aside", "sent-back-aside")
ASIDE_ROUNDS = 3  # lists of the open pull requests read in one pass, while each still holds one to close


class _Moved(Exception):
    """The record's mark is gone or changed since the act read it: nothing more is written."""


def set_aside(
    store: StageStore,
    tid: str,
    act: Act,
    s: Reading,
    doc: dict[str, Any],
    forge: ForgeFacts,
    *,
    holds: Callable[[list[dict[str, Any]]], Collection[int] | None],
    jobs: Collection[int] = (),
) -> Made:
    """Act on a record marked `set_aside_from` (§4.9c *A design begun after a build starts clean*): close the build's
    open pull requests, write the entry a design, and clear the mark; or, where the record's pull request merged first,
    remove the mark. Where **Back to design…** was pressed (`sent-back-aside`), the press wrote the entry, so the act
    closes the pull requests and then the record. **The repo's lock is not held over a call to the forge**: each write
    reads the record again and is made only while the mark stands. A crash between two writes loses nothing, since a
    later pass reads what is done by the record's numbers. `holds` reads which of given rows a live session holds, None
    while a node is unread."""
    with store.locked():
        record = store.entry(tid)
        if record is None or choose(record, s) != act:
            return Made(False, "the record moved since it was read")
        mark = dict(record["set_aside_from"])
    try:
        if act.case == "unset-aside":
            return _merged_first(store, tid, mark, forge)
        return _set_aside(store, tid, mark, doc, forge, holds, jobs, back=act.case == "sent-back-aside")
    except _Moved:
        return Made(False, "the record moved since it was read")
    except (Refused, board.Refused) as e:
        return Made(False, str(e))


def _write_marked(
    store: StageStore, tid: str, mark: Mapping[str, Any], why: str, change: Callable[[dict[str, Any]], None]
) -> dict[str, Any]:
    """`change` the record under the lock, only while it still carries the mark the act read."""
    with store.locked():
        record = store.entry(tid)
        now = (record or {}).get("set_aside_from")
        if record is None or not now or now.get("stage") != mark.get("stage"):
            raise _Moved()
        change(record)
        store.put_entry(record, why, again=True)
        return record


def _filing_only(forge: ForgeFacts, files: Collection[str]) -> bool:
    return reports.filing(files, workorders.filing_paths(forge.directory))


def _merged_first(store: StageStore, tid: str, mark: Mapping[str, Any], forge: ForgeFacts) -> Made:
    """The record's pull request merged before the act: its merge removes the mark, since no design was begun. A filing
    pull request put no code on the default branch, so it is only dropped from the record and the act goes on."""
    record = store.entry(tid) or {}
    pr = record.get("pr")
    if not isinstance(pr, int):
        return Made(False, "the record moved since it was read")
    if _filing_only(forge, forge.files_of(pr)):
        _write_marked(store, tid, mark, f"#{pr} merged, a filing", lambda r: r.update(branch=None, pr=None))
        return Made(True)

    def back(r: dict[str, Any]) -> None:
        del r["set_aside_from"]
        r.update(stage=mark["stage"], holder=None, waits=None, offers=0, entered_at=_now())

    _write_marked(store, tid, mark, f"#{pr} merged: no design is begun, back at {mark['stage']}", back)
    return Made(True)


def _filed(forge: ForgeFacts, tid: str, number: int) -> list[str]:
    """The ledger and board files pull request `number` changes, this entry's own file and its archive's left out."""
    paths = workorders.filing_paths(forge.directory)
    own = entryid.number(tid)

    def is_own(f: str) -> bool:
        m = entryid.FILE_RE.fullmatch(f.rsplit("/", 1)[-1])
        return m is not None and entryid.number(m.group(1)) == own

    return [f for f in forge.files_of(number) if reports.filing([f], paths) and not is_own(f)]


def _listed(record: Mapping[str, Any]) -> set[int]:
    return {x["pr"] for x in record.get("set_aside") or [] if isinstance(x, Mapping) and "pr" in x}


def _add_closed(store: StageStore, tid: str, mark: Mapping[str, Any], number: int, head: str, filed: list[str]) -> None:
    def change(r: dict[str, Any]) -> None:
        row = {"pr": number, "head": head, "at": _now(), "filed": filed}
        r["set_aside"] = [x for x in r.get("set_aside") or [] if x.get("pr") != number] + [row]
        now = r["set_aside_from"]
        now["closed"] = [*(n for n in now.get("closed") or [] if n != number), number]
        if r.get("pr") == number:
            r.update(branch=None, pr=None)

    _write_marked(store, tid, mark, f"set #{number} aside", change)


def _close_one(
    store: StageStore,
    tid: str,
    mark: Mapping[str, Any],
    doc: Mapping[str, Any],
    forge: ForgeFacts,
    n: int,
    b: str,
    h: str,
) -> None:
    stage = _stage_or_none(dict(doc), str(mark.get("stage"))) or {"name": mark.get("stage")}
    said = (
        f"{tid} goes back to design: {stage['name']} left it ({mark.get('reason') or 'no reason given'}). "
        "This pull request is closed unmerged and keeps what was written."
    )
    forge.close_pull_request(n, said, b)
    _add_closed(store, tid, mark, n, h, _filed(forge, tid, n))


def _set_aside(  # noqa: C901 — TD-3724
    store: StageStore,
    tid: str,
    mark: Mapping[str, Any],
    doc: Mapping[str, Any],
    forge: ForgeFacts,
    holds: Callable[[list[dict[str, Any]]], Collection[int] | None],
    jobs: Collection[int],
    *,
    back: bool = False,
) -> Made:
    record = store.entry(tid) or {}
    own = record.get("pr")
    waiting: list[str] = []
    if isinstance(own, int):  # the one the record names, its state read by its number
        pr = forge.pull_request(None, own)
        if pr is None:
            raise Refused(f"pull request #{own} could not be read: try again")
        if pr.state == "MERGED":
            if not back:  # sent back: nothing of a merged one is left to close, and the record closes
                return _merged_first(store, tid, mark, forge)
        elif pr.state == "CLOSED":  # by a person, or by a pass that then crashed
            _add_closed(store, tid, mark, own, pr.head, _filed(forge, tid, own))
        else:
            held_now = holds([{"number": own, "branch": pr.branch, "state": "open"}])
            if held_now is None or own in held_now:
                return Made(True, f"waits: #{own} may be held by a live session")
            _close_one(store, tid, mark, doc, forge, own, pr.branch, pr.head)
    for _ in range(ASIDE_ROUNDS):  # a list asked after the last close holds none left to close
        record = store.entry(tid) or {}
        rows = forge.open_pull_requests()
        held_now = holds(rows)
        if held_now is None:
            return Made(True, "waits: a node with a checkout of the repo is unread")
        found = aside_work(tid, rows, held=held_now, jobs=jobs, passed=_listed(record), repo=store.root.name)
        left = [a for a in found if a.standing == "left"]
        if left:

            def leave(r: dict[str, Any], left: list[Aside] = left) -> None:
                rows_ = [{"pr": a.row["number"], "at": _now(), "left": a.why} for a in left]
                r["set_aside"] = [*(r.get("set_aside") or []), *rows_]

            _write_marked(store, tid, mark, "left another's pull request open", leave)
        waiting = [f"#{a.row['number']} {a.why}" for a in found if a.standing in ("wait", "unread")]
        closing = [a for a in found if a.standing == "close"]
        if not closing:
            break
        for a in closing:
            n, b = a.row["number"], str(a.row.get("branch") or "")
            # written on the record first: once closed, no list of open ones holds it
            _write_marked(store, tid, mark, f"found #{n} to set aside", lambda r, n=n, b=b: r.update(branch=b, pr=n))
            _close_one(store, tid, mark, doc, forge, n, b, str(a.row.get("head") or ""))
    else:
        return Made(False, "open pull requests of this entry keep appearing: none is closed past three lists a pass")
    if waiting:
        return Made(True, f"waits: {', '.join(waiting)}")
    record = store.entry(tid) or {}
    if back:

        def shut(r: dict[str, Any]) -> None:
            r.update(branch=None, pr=None)
            _close_sent_back(r)

        _write_marked(store, tid, mark, "closed: the entry went back to design, its build set aside", shut)
        return Made(True)
    closed = list((record.get("set_aside_from") or {}).get("closed") or [])
    stage = _stage_or_none(dict(doc), str(mark.get("stage"))) or {"name": mark.get("stage")}
    store.design_again(tid, str(stage["name"]), str(mark.get("reason") or "no reason given"), closed)

    def clear(r: dict[str, Any]) -> None:
        del r["set_aside_from"]
        r.update(verdicts={}, branch=None, pr=None, design_first=True)  # as the act just wrote the entry

    _write_marked(store, tid, mark, "its build is set aside: a design begins", clear)
    return Made(True)


def _rebuilt(record: Mapping[str, Any], doc: Mapping[str, Any], key: str) -> bool:
    """Whether the entry, at the stage `key` now, has an earlier build stage in its history: one it was moved from
    before the move that brought it here (§4.9c *A build that follows starts a new branch*), or one of the record
    **Back to design…** closed, whose set-aside pull requests this one took over (`built_before`)."""
    if record.get("built_before"):
        return True
    rows = [r for r in record.get("history") or [] if isinstance(r, Mapping)]
    into = [i for i, r in enumerate(rows) if r.get("to") == key and r.get("from") != key]
    if not into:
        return False
    stages = [_stage_or_none(dict(doc), str(r.get("from"))) for r in rows[: into[-1] + 1]]
    return any(st is not None and st.get("does") == "build" for st in stages)


def _design_read(record: Mapping[str, Any], doc: Mapping[str, Any]) -> bool:
    """Whether the entry's latest `work-pushed` row is a design stage's, so a review stage now reads a design (§4.9c
    *A design says what would make it not worth keeping*)."""
    for row in reversed(record.get("history") or []):
        if isinstance(row, Mapping) and row.get("outcome") == "work-pushed":
            st = _stage_or_none(dict(doc), str(row.get("from")))
            return st is not None and st.get("does") == "design"
    return False


def offer(  # noqa: C901 — TD-3724
    store: StageStore,
    tid: str,
    act: Act,
    s: Reading,
    doc: dict[str, Any],
    start: Callable[[str, Work], str | None],
    claim: Callable[[str, str], str | None],
    *,
    team: str,
    spent: Callable[[str], Any] | None = None,
    version: tuple[str, str] | None = None,
    copy: str | None | object = ANY,
    look: Callable[[], str | None] | None = None,
) -> Made:
    """Act 5: a fresh session of the stage holds the entry, with its claim, and the record says so. `start` returns the
    holder's address or None; `claim` returns why it was refused or None. **The repo's lock is not held while the
    session is created** (§4.9c act 5, TD-2587): under it the offer is chosen; it is let go, the session is created and
    takes its claim; it is taken again for the second look, and the record is written only where the record has the
    content the offer read (or is absent, as then), the team's copy of its flow is `copy` (what the team's turn left;
    `ANY` reads none) and `look` (the flow pick, the flow as read now, the team's started mark and the entry in the
    ledger, against what the pass read) finds nothing moved. Else nothing is written and the new session is named in
    `Made.end`, with `moved`, so it is ended and the next pass chooses again. A session whose claim or record could not
    be written is named in `Made.end` for the caller to end, and the next pass offers afresh. `team` is the team whose
    flow `doc` is, written on a new record. `spent` reads a session id's `models` sums, kept in the record's
    `spent_before` under the holder's bare id, so the row that ends it counts only its own run (§4.9c *Each holder
    leaves a `run`*); none, or one that raises, drops the id's value. `version` is the flow's canonical text and its
    hash (`stagerecord.flow_version`), written as the record's `flow_hash`, the text kept under `flows/versions/` in
    the same commit where the branch keeps none for it; None writes `flow_hash` null and keeps nothing (§4.9c *The
    flow's content hash*).

    **Where another home is listed, a first offer is two writes** (§4.4c, TD-3957): the record with no holder, before
    the session is created, and then, after it, the holder, as an entry offered again is written. The first is the
    claim: its push, never made again, is refused where the branch moved, so one home's lands and the other finds the
    entry taken. A home whose create then fails keeps the record and offers the entry again at a later pass."""
    with store.locked():
        record = store.entry(tid)
        if act.name != "offer" or choose(record, s) != act:
            return Made(False, "the record moved since it was read")
        was = deepcopy(record)  # the content the second look compares
        name = doc.get("name")
        first = record is None or bool(record.get("closed_at"))
        reopened = record is not None and first  # its closed record is copied in the offer's commit (§4.9c)
        if record is None or first:  # a reopened entry's closed record carries nothing over (§4.9c)
            key = flow3.way_in(doc, s.design)
            row = act.work.pr if act.work is not None and act.work.state == "take" else None
            branch, pr = (row.get("branch"), row.get("number")) if row else (None, None)
            carried = (record or {}).get("carried")  # an entry moved from another team goes on from what is pushed
            if carried and s.carried_open and row is None:  # never for a reopened entry, nor over a fresher find
                branch, pr = carried.get("branch"), carried.get("pr")
        else:
            key, branch, pr = str(record["stage"]), record.get("branch"), record.get("pr")
        if key is None or not name:
            return Made(False, "the flow has no stage that takes this entry")
        came, answer = _came(record, key) if record is not None and not first else (None, None)
        handed = not first or bool((record or {}).get("sent_back_closed"))
        listed = tuple(x for x in (record or {}).get("set_aside") or [] if isinstance(x, Mapping)) if handed else ()
        rebuilt = not first and _rebuilt(record or {}, doc, key)
        design_read = not first and _design_read(record or {}, doc)
        mark, promised = _wait_mark(record or {}, doc, s) if not first else ("", False)

        judged = not first and isinstance(pr, int) and _read_verdict(record or {}, pr)

        def entering(holder: str | None) -> dict[str, Any]:
            new = {**new_record(tid, str(name), key, team=team, holder=holder), "branch": branch, "pr": pr}
            new["sent_back"] = s.sent_backs
            new["live_check"] = s.live_check
            new["design_first"] = s.design
            if listed:  # taken over from the record **Back to design…** closed
                new["set_aside"] = [dict(x) for x in listed]
                new["built_before"] = any("left" not in x for x in listed)
            return new

        def beside_it(written: dict[str, Any]) -> dict[str, str]:
            """`written`'s flow hash set, and the files its write carries with it: a reopened entry's closed copy and
            a flow version the branch keeps none of."""
            written["flow_hash"] = version[1] if version is not None else None
            kept: dict[str, str] = store.copy_closed(tid) if reopened else {}
            if version is not None and store.version(version[1]) is None:
                kept[store.version_path(version[1])] = version[0]
            return kept

        if first and store.beside():
            claimed = entering(None)
            also = beside_it(claimed)
            store.put_entry(claimed, f"taken at {key}, its holder to follow", also=also)
            record, was, first, reopened = store.entry(tid), store.entry(tid), False, False
    # the lock is let go while the session is created (§4.9c act 5): an `ao stage end` of another entry is answered
    try:
        work = Work(tid, branch, pr, came, answer, live_check=s.live_check, set_aside=listed, rebuilt=rebuilt,
                    design_read=design_read, group=s.group, wait_mark=mark, wait_lines=s.wait_lines,
                    wait_promised=promised, verdict_given=judged)  # fmt: skip
        holder = start(key, work)
    except NoRoom as e:  # held for room: nothing more written, no refusal counted (§4.9 *Room on a host*, TD-2512)
        return Made(False, "held for room on its host", room=e.room)
    except NotStarted as e:  # the reason the note of a refusal that stands names (TD-2582)
        return Made(False, f"no session was started: {e}")
    if holder is None:
        return Made(False, "no session was started")
    sums = _spent_at_offer(spent, holder, tid)
    try:
        if refused := claim(holder, tid):
            return Made(False, f"the claim was refused: {refused}", end=holder, claim_refused=refused)
        with store.locked():  # the second look: each reading has the content the offer read, else nothing is written
            if moved := _second_look(store, store.entry(tid) != was, team, copy, look):
                return Made(False, f"{CREATE_MOVED}: {moved}", end=holder, moved=True)
            if record is None or first:
                record = entering(holder)
            else:  # a count a loss left stands, so the next loss is the second
                record.update(holder=holder, offers=max(int(record.get("offers") or 0), 1))
            before = dict(record.get("spent_before") or {})
            if sums is None:
                before.pop(bare(holder), None)
            else:
                before[bare(holder)] = sums
            record["spent_before"] = before
            kept = beside_it(record)
            # the one-write first offer takes work, so it is never made again; a held record's holder is
            store.put_entry(record, f"offered at {key} to {holder}", also=kept, again=not first)
    except StateMoved:  # no refusal: the started session is ended and the act chosen again (§4.9c)
        return Made(False, MOVED, end=holder, moved=True)
    except Exception as e:  # noqa: BLE001 — whatever failed, a started session must not be left unnamed
        return Made(False, f"the offer did not finish: {e}", end=holder)
    return Made(True)


CREATE_MOVED = "what the offer read moved while its session was created; nothing was written, and it is chosen again"


def _wait_mark(record: Mapping[str, Any], doc: Mapping[str, Any], s: Reading) -> tuple[str, bool]:
    """What a review stage is told its pull request's wait is (§4.9c *A build whose entry has to wait*): `build` where
    the record marks it `build_waits`, `check` where a live check's `check_waits` does, else ""; and whether the
    newest end of a build stage on the record is a `build-waits`, which adds the Log line with the reason."""
    pr = record.get("pr")
    if pr and record.get("build_waits") == pr:
        builds = {
            flow3.key_of(st.get("name"))
            for st in doc.get("stages") or []
            if isinstance(st, Mapping) and st.get("does") == "build"
        }
        ends = [
            r
            for r in record.get("history") or []
            if isinstance(r, Mapping) and r.get("from") in builds and r.get("by") != HOME
            and r.get("outcome") != "answer"
        ]  # fmt: skip
        return "build", bool(ends) and ends[-1].get("outcome") == BUILD_WAITS
    if pr and s.live_check and record.get("check_waits") == pr:
        return "check", False
    return "", False


def _second_look(
    store: StageStore,
    record_moved: bool,
    team: str | None,
    copy: str | None | object,
    look: Callable[[], str | None] | None,
) -> str | None:
    """What moved while an offer's session was created (§4.9c act 5), under the repo's lock: its record, the team's
    copy of its flow (against `copy`, what the team's turn left; `ANY` reads none) or what `look` reads again (the flow
    pick, the flow as read now, and for an entry its team's started mark and its ledger entry). None: nothing did."""
    if record_moved:
        return "its record moved"
    if copy is not ANY and team and store.flow(team) != copy:
        return f"team {team}'s copy of its flow moved"
    return look() if look is not None else None


def _spent_now(spent: Callable[[str], Any] | None, holder: Any, tid: str) -> Any:
    """The held holder's id's sums as the home's write finds them, or None where there is none, no reader, or it raised
    (logged): the row is written with `models` null, never refused."""
    if spent is None or not holder:
        return None
    try:
        return spent(bare(holder))
    except Exception:
        log.warning("%s: the spend reading for its holder's row failed; the row's models is null", tid, exc_info=True)
        return None


def _spent_at_offer(spent: Callable[[str], Any] | None, holder: str, tid: str) -> Any:
    """The holder's id's sums as the offer finds them, or None where there is no reader or it raised (logged)."""
    if spent is None:
        return None
    try:
        got = spent(bare(holder))
    except Exception:
        log.warning("%s: the spend reading at its offer failed; its run's models will be null", tid, exc_info=True)
        return None
    return got if isinstance(got, Mapping) else None


def sweep_closed(store: StageStore, now: datetime | None = None, ours: Callable[[], bool] | None = None) -> list[str]:
    """Move the closed records kept their thirty days to their closed copies, bytes unchanged, in one commit (§4.9c *A
    closed record is kept thirty days*). Every team's, a deleted team's among them, by the home that does the repo's
    shared work alone: `ours` is read in this write's span (§4.4c *Work that belongs to no team*)."""
    with store.locked():
        gone = sorted(tid for tid, r in store.seen().items() if closed_expired(r, now))
        if gone and ours is not None and not ours():
            return []
        if gone:
            store.keep_closed(gone, f"kept {len(gone)} closed record(s) past thirty days as closed copies")
    return gone
