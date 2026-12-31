"""The explainer's jobs (design §4.9i *What is explained* and *The session*, TD-4167).

Each question that waits on the person is read by a fresh session of the built-in seat `explainer`, which writes a short
explanation onto the question's own job record, `explain-TD-<n>`. `read_questions` is the trigger: every question the
ledger's reading and the stage records hold, and whether it is due now. `seat_pass` keeps one record for each, open
while the question is, and takes one act on it: a session offered (one at a time in a repo, the oldest `due` first),
offered again once where it was lost or silent, given up on at the second loss with no notice, sent a line at rest, or
ended once the question is answered, put off, replaced or gone. The session's own end is `stage_explain_end`.

It is no job of `stage_job`'s two seats: its end opens no pull request and enters no stage of a flow, and its second
loss reaches nobody.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sessionorc import board, entryid, ledger, ledgerboard, workorders
from shiftlead import stage_job, stage_job_make, stage_start
from shiftlead.stage_acts import cannot_nudge
from shiftlead.stage_job import JobAct, JobReading
from shiftlead.stage_job_make import JobReach
from shiftlead.stage_job_pass import JobFacts, JobStep, busy
from shiftlead.stage_job_start import lane_of
from shiftlead.stage_make import Made
from shiftlead.stage_read import holder_on
from shiftlead.stagerecord import StageStore, StateError, StateMoved

log = logging.getLogger(__name__)

SEAT = stage_job.EXPLAINER
TextOf = Callable[[str], str | None]


@dataclass(frozen=True)
class Question:
    """One entry's question as read this pass. `digest` is `board.question_digest`'s over its Ask and Answers, None
    where the entry's text could not be read; `due` False holds the record with nothing started (asked early, being
    rewritten after **Not clear**, unread); `told` is what its session is told of the question itself."""

    entry: str
    digest: str | None
    due: bool = True
    told: Mapping[str, Any] = field(default_factory=dict)
    unclear: bool = False


def key_of(entry: str) -> str:
    return stage_job.key_of(SEAT, entry)


def new_record(entry: str, digest: str, now: str) -> dict[str, Any]:
    """A question's record, written as it is first read due (§4.9i *Its record*): a job record's fields, and `due`,
    `question`, `words`, `explained` and `items`."""
    return {
        "id": key_of(entry),
        "seat": SEAT,
        "object": entry,
        "team": None,
        "flow": None,
        "stage": None,
        "holder": None,
        "branch": None,
        "pr": None,
        "entered_at": now,
        "counts": {},
        "moves": 0,
        "offers": 0,
        "waits": None,
        "verdicts": {},
        "history": [],
        "closed_at": None,
        "due": now,
        "question": digest,
        "words": None,
        "explained": None,
        "items": [],
        "given_up": None,
    }


def reworded(record: Mapping[str, Any], digest: str) -> dict[str, Any]:
    """The record of a question put in other words: `due`, `explained` and `items` stand, and only `question` and
    `words` start again, with the offers of the old words."""
    return {**record, "question": digest, "words": None, "holder": None, "offers": 0, "given_up": None}


# -- the trigger ----------------------------------------------------------------------------------------------


def _line(label: str, consequence: str) -> str:
    return f"{label}{ledgerboard.CONSEQUENCE_SEP}{consequence}" if consequence else label


def _need_in(text: str, today: date) -> Mapping[str, Any] | None:
    """The person's decision record of an entry read from its own text, None where the text holds no such gate."""
    needs = ledgerboard.person_needs([f"Ledgerboard: {ledgerboard.MOVED_MAJOR}\n", text], today)
    return next((n for n in needs if n["kind"] == "decision" and ledger.persons_own(n)), None)


def _record_question(record: Mapping[str, Any], text: str | None, shown: bool, today: date) -> Question | None:
    """A question the home's own stage record holds and the ledger's reading does not show yet: its intent, or the
    question it landed. `shown`: the reading holds a question for the entry. The reading is up to REPOS_EVERY older
    than the text, so a landed question whose mark the text carries is kept from the record until the reading shows
    it, unless the text itself shows it answered or put off. It is held, not due, where it is being rewritten after
    **Not clear** or the text asks other words than were marked."""
    q, digest, due, unclear = record.get("intent"), None, True, False
    if not q:
        q = record.get("asked") if record.get("waits") == "person" else None
        if not q or text is None:
            return None
        if str(q.get("nonce")) in text:
            need = None if shown else _need_in(text, today)
            if need is None:
                return None
            unclear = ledger.not_clear(need)
            if need.get("state") in ("waiting", "answered") and not unclear:
                return None
            digest = board.entry_digest(text)
            due = not unclear and digest in (None, board.mark_digest(str(q.get("nonce"))))
    if q.get("person") not in (None, ledger.PERSON_OWNER):
        return None
    parts = q.get("parts") or {}
    told = {
        "ask": q.get("ask"),
        "answers": [str(a) for a in q.get("answers") or {}],
        "recommend": parts.get("recommend"),
        "because": parts.get("because"),
        "context": q.get("context"),
        "pr": record.get("pr"),
    }
    digest = digest or board.mark_digest(str(q.get("nonce")))
    return Question(str(record.get("id")), digest, due=due, told=told, unclear=unclear)


def _moved_question(e: Mapping[str, Any], text: str | None) -> Question | None:
    """A moved repo's entry (§4.4b): its question while its record reads `now`, held where it is asked early or being
    rewritten; None once answered or put off (*Not yet*), and where the gate is not the person's."""
    need = e.get("need")
    if not isinstance(need, Mapping) or need.get("kind") != "decision" or not ledger.persons_own(need):
        return None
    unclear = ledger.not_clear(need)
    if need.get("state") not in ("now", "early") and not unclear:
        return None
    answers = need.get("answers") or []
    told = {
        "ask": need.get("sentence"),
        "answers": [_line(str(a.get("label")), str(a.get("consequence") or "")) for a in answers],
        "recommend": next((str(a.get("label")) for a in answers if a.get("recommended")), None),
        "because": need.get("recommended"),
        "context": need.get("context"),
        "caveats": need.get("caveats"),
    }
    due = not unclear and not ledger.is_early(e)
    digest = board.entry_digest(text) if text is not None else None
    return Question(str(e["id"]), digest, due=due and digest is not None, told=told, unclear=unclear)


def _unmoved_question(e: Mapping[str, Any], text: str | None, answered: Collection[str], since: str) -> Question | None:
    """An entry of a repo that has not moved: what the card draws as a Decide item. None where a decided board line
    answers it, or a *kept waiting* line puts it off."""
    if ledger.item_kind(e) != "decision" or str(e["id"]) in answered:
        return None
    if str((e.get("kept_waiting") or {}).get(f"decision ({ledger.PERSON_OWNER})") or "") >= since:
        return None
    told = {"ask": e.get("ask"), "answers": [], "context": "\n".join(e.get("detail") or [])}
    digest = board.entry_digest(text) if text is not None else None
    got = ledgerboard.entry_answers(text) if digest and text is not None else None
    if got:
        told["answers"] = list(got["answers"])
    return Question(str(e["id"]), digest, due=digest is not None, told=told)


def read_questions(
    entries: Iterable[Mapping[str, Any]],
    records: Mapping[str, Mapping[str, Any]],
    text_of: TextOf,
    *,
    orders: Iterable[Mapping[str, Any]] = (),
    now: datetime,
) -> dict[str, Question]:
    """Each question the reading holds, by its entry. `entries` are the home's reading of the ledger, `records` the
    stage records, whose intent is due from the moment the record holds it (§4.9c), `text_of` an open entry's text at
    the default branch, and `orders` the board's decided lines. An entry with none is absent: its question is answered,
    put off or gone, but for a question its stage record holds that the reading does not show yet. Whichever gave the
    question, what is told of it carries the open stage record's pull request (§4.9i *It is told*)."""
    since = (now.astimezone(UTC).date() - timedelta(days=29)).isoformat()  # *Not yet* asks again after 30
    answered = {t for o in orders if (t := workorders.design_of(dict(o)))}
    out: dict[str, Question] = {}
    for e in entries:
        tid = str(e.get("id"))
        if not entryid.ID_RE.fullmatch(tid):
            continue  # an unnumbered entry has no record key
        if e.get("moved"):
            if not e.get("need"):
                continue
            q = _moved_question(e, text_of(tid))
        else:
            if ledger.item_kind(e) != "decision":
                continue
            q = _unmoved_question(e, text_of(tid), answered, since)
        if q is not None:
            out[tid] = q
    _add_stage_records(out, records, text_of, now.astimezone(UTC).date())
    return out


def _add_stage_records(
    out: dict[str, Question], records: Mapping[str, Mapping[str, Any]], text_of: TextOf, today: date
) -> None:
    """Into `out`, each question an open stage record holds that the reading does not show yet, and on every question
    of an entry with one its record's pull request."""
    for tid, r in records.items():
        if r.get("closed_at"):
            continue
        held = bool(r.get("intent")) or r.get("waits") == "person"
        if held and (q := _record_question(r, text_of(tid), tid in out, today)) is not None:
            out[tid] = q
        if tid in out and r.get("pr"):
            out[tid] = replace(out[tid], told={**out[tid].told, "pr": r["pr"]})


def items_of(boards: Mapping[str, Any] | None) -> dict[str, list[str]]:
    """The open board items that carry each entry's question, in a repo that has not moved (§4.9i *Its record*)."""
    out: dict[str, list[str]] = {}
    for b in (boards or {}).get("boards") or []:
        for item in b.get("items") or []:
            tid = workorders.design_of(dict(item))
            if tid and item.get("key"):
                out.setdefault(tid, []).append(str(item["key"]))
    return out


# -- what the home draws --------------------------------------------------------------------------------------


def published(records: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """What the home draws of the explainer's open records (§4.9i *The card*), by entry: `{question, words, pr}`,
    `question` the digest the words or the session are of, `words` None while a session has it. A record with neither
    words nor a holder, or one given up on, draws nothing and is left out."""
    out: dict[str, dict[str, Any]] = {}
    for r in records.values():
        if not isinstance(r, Mapping) or r.get("seat") != SEAT or r.get("closed_at"):
            continue
        words = r.get("words")
        if not words and (not r.get("holder") or r.get("given_up") == r.get("question")):
            continue
        asked = r.get("asked") or {}
        out[str(r.get("object"))] = {
            "question": r.get("question"),
            "words": dict(words) if words else None,
            "pr": asked.get("pr") or asked.get("design_pr"),
        }
    return out


# -- what the session is told ---------------------------------------------------------------------------------

_ANSWER_LOG = ('answer "', "answered:", "not clear")


def _log_answers(text: str | None) -> list[str]:
    """The person's answers on an entry, from its Log, with any note."""
    try:
        lines = ledgerboard.log_lines(text or "")
    except ledgerboard.Refused:
        return []
    return [
        f"{x.get('date')}: {x.get('text')}" for x in lines if any(m in str(x.get("text")).lower() for m in _ANSWER_LOG)
    ]


def told_of(
    q: Question, record: Mapping[str, Any], entries: Iterable[Mapping[str, Any]], text_of: TextOf
) -> dict[str, Any]:
    """What an offer keeps on the record for the brief (§4.9i *It is told*): the question and, read now, its entry, the
    entry that is part of, the open entries that wait on it, and the person's answers on both."""
    entries = [dict(e) for e in entries]
    by_id = {str(e.get("id")): e for e in entries}
    mine = by_id.get(q.entry) or {}
    parent = str(mine.get("part_of") or "")
    waiting = [
        f"{e['id']}: {e.get('title') or ''}"
        for e in entries
        if any(entryid.same(b, q.entry) for b in e.get("blocked_ids") or [])
    ]
    answers = _log_answers(text_of(q.entry))
    if parent:
        answers += [f"{parent}, {line}" for line in _log_answers(text_of(parent))]
    told = {
        **q.told,
        "title": mine.get("title"),
        "parent": parent or None,
        "parent_title": (by_id.get(parent) or {}).get("title"),
        "design_pr": mine.get("design_pr"),
        "waiting": waiting,
        "given": answers,
    }
    if record.get("unclear"):
        told["unclear"] = record["unclear"]
    return told


# -- the pass -------------------------------------------------------------------------------------------------


@dataclass
class _Pass:
    store: StageStore
    f: JobFacts
    reach: JobReach
    entries: list[Mapping[str, Any]]
    text_of: TextOf
    elsewhere: Callable[[str | None], bool]
    ours: Callable[[], bool] | None


def _unended(p: _Pass, key: str, holder: Any, act: JobAct) -> JobStep | None:
    """`holder` ended before the write that takes its record from it: None once it is, else the failed step, with
    nothing written, so the record still names the session and the next pass tries again."""
    if not holder:
        return None
    try:
        p.reach.end(str(holder))
    except Exception as e:  # noqa: BLE001 — reported as the record's step, and tried again
        log.exception("ending %s for the act on %s failed", holder, key)
        return JobStep(key, act=act, made=Made(False, f"its session could not be ended: {e}"), unended=str(holder))
    return None


def _close(p: _Pass, record: Mapping[str, Any]) -> JobStep:
    key, act = str(record["id"]), JobAct("reconcile", "object-gone")
    if failed := _unended(p, key, record.get("holder"), act):
        return failed
    p.store.put_job(stage_job.closed(record), "closed: its question is answered or gone", again=True)
    return JobStep(key, act=act, made=Made(True))


def _keep(p: _Pass, key: str, record: Mapping[str, Any] | None, q: Question, items: list[str], now: str) -> JobStep:
    """The record of a question that stands: written as it is first read due, its words started again where the
    question is put in other words (its session ended first), and its board items kept."""
    if record is None or record.get("closed_at"):
        if not q.due or q.digest is None or (p.ours is not None and not p.ours()):
            return JobStep(key)
        was = {"unclear": record["unclear"]} if record and record.get("unclear") else {}  # told again (*It is told*)
        new = {**new_record(q.entry, q.digest, now), "items": items, **was}
        p.store.put_job(new, "a question is due", again=False)
        return JobStep(key, act=JobAct("pass", "new"), made=Made(True))
    new, act = dict(record), JobAct("reconcile", "reworded")
    if q.unclear:  # the words of the latest **Not clear**
        new["unclear"] = {k: q.told.get(k) for k in ("ask", "answers")}
    if q.digest is not None and q.digest != record.get("question"):
        if failed := _unended(p, key, record.get("holder"), act):
            return failed
        new = reworded(new, q.digest)
    new["items"] = list(dict.fromkeys([*(record.get("items") or []), *items]))
    if new == dict(record):
        return JobStep(key)
    p.store.put_job(new, "the question moved", again=True)
    return JobStep(key, act=act, made=Made(True))


def _give_up(p: _Pass, record: Mapping[str, Any], why: str) -> JobStep:
    """These words are not tried again: the question stays as it is, with no notice (§4.9i *The session*)."""
    key, act = str(record["id"]), JobAct("reconcile", "given-up")
    if failed := _unended(p, key, record.get("holder"), act):
        return failed
    new = {**record, "holder": None, "given_up": record.get("question")}
    p.store.put_job(new, f"given up on: {why}", again=True)
    return JobStep(key, act=act, made=Made(True))


def _offer(p: _Pass, key: str, q: Question, act: JobAct) -> JobStep:
    """A session offered on the record as it stands, told the question as read now. A holder it takes the place of is
    ended first, since a live session holds the name."""
    was = p.store.job(key)
    if was is None:
        return JobStep(key)
    record = deepcopy(was)
    held, freed = record.get("holder"), False
    if held:
        try:
            freed = bool(p.reach.end(str(held)))
        except Exception as e:  # noqa: BLE001 — nothing is started beside it; the next pass tries again
            return JobStep(key, act=act, made=Made(False, f"the silent session could not be ended: {e}"))
    team = record.get("team") if record.get("team") in p.f.started else p.f.first_started
    record.update(holder=None, team=team, asked=told_of(q, record, p.entries, p.text_of))
    made = stage_job_make.offer(p.store, record, act, p.reach, was, freed, p.ours)
    if made.end and (failed := _unended(p, key, made.end, act)):
        return failed  # the started session is named nowhere: its end is refused, and it is left to the tick
    return JobStep(key, act=act, made=made)


def _held(p: _Pass, key: str, record: Mapping[str, Any], q: Question) -> JobStep:
    """The one act on a record a session holds: offered again once where it was lost or silent, then given up on; sent
    a line at rest."""
    holder = str(record["holder"])
    at = holder.partition("@")
    if at[1] and at[2] not in p.f.read_nodes:
        return JobStep(key, read=False)
    s = p.f.sessions.get(holder)
    h = holder_on(s, lane_of(record), p.f.now, open_ask=holder in p.f.open_asks, disk_full=p.f.disk_full)
    if h.nudge_due and p.f.may_start and not (h.lost or h.silent or h.ended_by_stop or h.stuck):
        got = stage_start.nudge_holder(p.reach.nudge, holder, h.rest, h.idle_for, "job", key, disk=h.spell_stopped)
        if got.get("skipped") != "build":
            return JobStep(key, act=JobAct("nudge"), made=Made(True, str(got.get("answer") or "left")))
        h = cannot_nudge(h)
    if not (h.lost or h.silent or h.ended_by_stop or h.stuck):
        return JobStep(key)
    reading = JobReading(may_start=p.f.may_start and q.due, holder=h)
    act = stage_job.offer_again(record, h, reading)
    if act is None:
        return JobStep(key)
    if act.case == "to-person":
        return _give_up(p, record, "two sessions in a row were lost or went silent")
    return _offer(p, key, q, act)


def _act(steps: list[JobStep], key: str, do: Callable[[], JobStep]) -> None:
    """One record's act onto the pass's steps: one question's failure must not stop the pass over the others."""
    try:
        steps.append(do())
    except StateMoved:  # nothing was written: the act is chosen again at the next pass (§4.9c)
        log.info("an act on %s found the state branch moved; it is chosen again", key)
    except Exception as e:  # noqa: BLE001 — logged and reported as the record's step
        log.exception("an act on %s failed", key)
        steps.append(JobStep(key, made=Made(False, f"the act failed: {e}")))


def _settle(
    p: _Pass,
    steps: list[JobStep],
    records: Mapping[str, dict[str, Any]],
    wanted: Mapping[str, Question],
    theirs: Collection[str],
    items: Mapping[str, list[str]],
    stamp: str,
) -> None:
    """Each record closed or kept by its question."""
    for key, record in records.items():
        if key not in wanted and key not in theirs and not record.get("closed_at"):
            _act(steps, key, lambda record=record: _close(p, record))
    for key, q in wanted.items():
        if key not in theirs:
            got = items.get(q.entry, [])
            _act(steps, key, lambda key=key, q=q, got=got: _keep(p, key, records.get(key), q, got, stamp))


def _offer_one(p: _Pass, steps: list[JobStep], mine: Iterable[dict[str, Any]], wanted: Mapping[str, Question]) -> None:
    """The oldest `due` first, until one session starts or is held for room."""
    for r in sorted(mine, key=lambda r: (str(r.get("due") or ""), str(r["id"]))):
        key = str(r["id"])
        q = wanted[key]
        if r.get("holder") or r.get("words") or r.get("given_up") == r.get("question") or not q.due:
            continue
        _act(steps, key, lambda key=key, q=q: _offer(p, key, q, JobAct("offer")))
        made = steps[-1].made if steps else None
        if made and (made.made or made.room is not None):
            return  # one session a pass; one held for room holds the seat's place (§4.9 *Room on a host*)


def seat_pass(
    store: StageStore,
    questions: Mapping[str, Question],
    f: JobFacts,
    reach: JobReach,
    *,
    entries: Iterable[Mapping[str, Any]],
    text_of: TextOf,
    items: Mapping[str, list[str]] | None = None,
    elsewhere: Callable[[str | None], bool] = lambda _team: False,
    ours: Callable[[], bool] | None = None,
) -> tuple[JobStep, ...] | None:
    """One pass over the explainer's records: each closed or kept by its question, then the holders' acts, then one
    offer where no session of the seat is live, the oldest `due` first. None: the records could not be read."""
    p = _Pass(store, f, reach, list(entries), text_of, elsewhere, ours)
    try:
        records = _records(store)
    except (StateError, ValueError):
        log.exception("the explainer's records could not be read")
        return None
    stamp = f.now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    wanted = {key_of(t): q for t, q in questions.items()}
    steps: list[JobStep] = []
    theirs = {k for k, r in records.items() if not r.get("closed_at") and r.get("team") and elsewhere(r.get("team"))}
    _settle(p, steps, records, wanted, theirs, items or {}, stamp)
    try:
        records = _records(store)
    except (StateError, ValueError):
        log.exception("the explainer's records could not be read")
        return tuple(steps)
    mine = [r for k, r in records.items() if k in wanted and k not in theirs and not r.get("closed_at")]
    for r in mine:
        q = wanted[str(r["id"])]
        # one of other words is `_keep`'s to end, which failed or has yet to run
        if r.get("holder") and q.digest in (None, r.get("question")):
            _act(steps, str(r["id"]), lambda r=r, q=q: _held(p, str(r["id"]), r, q))
    started_now = any(s.act is not None and s.act.name in ("offer", "offer-again") and s.made for s in steps)
    if f.may_start and f.started and not started_now and not any(busy(r, f) for r in records.values()):
        _offer_one(p, steps, mine, wanted)
    return tuple(steps)


def _records(store: StageStore) -> dict[str, dict[str, Any]]:
    with store.reading():
        keys = [k for k, r in store.seen_jobs().items() if isinstance(r, Mapping) and r.get("seat") == SEAT]
        return {k: got for k in keys if (got := store.job(k)) is not None}
