"""A notice of the machinery's own (design §4.4b *A notice of the machinery's own is read from the record that holds
it*, TD-3599).

A job or an audit's run that goes to the person writes nothing in any repo. Its record holds why (`person_reason`,
`person_since`), and `notices` derives from the records, each pass, what a surface draws: none is stored. A notice tests
its object itself, so it goes once a job's pull request is merged or closed or its board line is no longer decided, and
an audit's once a run reads its range again or the flow no longer names it. `offer_again` and `dismiss` are the person's
two presses. `retire` closes, once, the board lines the home wrote before this.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from sessionorc import workorders
from shiftlead import flow3, stage_audit, stage_job
from shiftlead.stage_end import Refused
from shiftlead.stage_job_start import SEAT_WORDS, lane_of
from shiftlead.stagerecord import StageStore

log = logging.getLogger(__name__)

# the key of an audit's notice, its run record's `(team, audit)`; a job's is its record's own key
AUDIT_KEY = "audit:"
UNSAID = "it waits on you"  # a record written before `person_reason` was, with no history row that says why

# the two sentences the home wrote on a board before notices: what `retire` closes, and nothing else
_JOB_LINE = re.compile(
    rf"The built-in seat for (?:{'|'.join(map(re.escape, SEAT_WORDS.values()))}) stopped on (?:board|pr):[^\s:]+: "
    r".*Close this line to have it offered again\.\s*\Z",
    re.DOTALL,
)
_AUDIT_LINE = re.compile(
    r"The audit \S+ of team \S+ stopped in its run.*Its next run comes on its clock\.\s*\Z", re.DOTALL
)


def _reason(record: Mapping[str, Any]) -> str:
    """Why a job waits on the person: its own `person_reason`, else its newest history row to the person."""
    if said := str(record.get("person_reason") or ""):
        return said
    for row in reversed(record.get("history") or []):
        if isinstance(row, Mapping) and row.get("to") == "person" and row.get("reason"):
            return str(row["reason"])
    return UNSAID


def _job_notice(
    key: str,
    record: Mapping[str, Any],
    rows: Mapping[int, Mapping[str, Any]],
    orders: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any] | None:
    reason = _reason(record)
    if record.get("dismissed") == reason:
        return None
    seat, obj = str(record.get("seat") or ""), str(record.get("object") or "")
    pr, entry = record.get("pr") if isinstance(record.get("pr"), int) else None, None
    if seat == "board-answers":
        order = orders.get(key)
        if order is None:
            return None  # its line is closed or no longer decided, or no answer stands: the object is gone
        entry = obj if stage_job.is_answer(obj) else workorders.design_of(dict(order))
    elif record.get("kind") == stage_job.CARRY:  # its object is closed from the start: it goes when its own merges
        if pr is not None and str((rows.get(pr) or {}).get("state") or "") == "merged":
            return None
    else:
        pr = int(obj) if obj.isdigit() else pr
        if pr is not None and str((rows.get(pr) or {}).get("state") or "open") != "open":
            return None  # merged or closed
    row = rows.get(pr) if pr is not None else None
    return {
        "key": key,
        "team": str(record.get("team") or ""),
        "job": True,
        "seat": SEAT_WORDS.get(seat, seat),
        "object": lane_of(record),
        "pr": pr,
        "entry": entry,
        "url": str((row or {}).get("url") or ""),
        "reason": reason,
        "since": str(record.get("person_since") or record.get("entered_at") or ""),
        "count": int(record.get("stops") or 1),
    }


def _audit_notice(
    team: str, name: str, run: Mapping[str, Any], docs: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any] | None:
    reason = str(run.get("person_reason") or "")
    if not reason or run.get("person_line") or run.get("dismissed") == reason or stage_audit.read_its_range(run):
        return None
    doc = docs.get(team)
    if doc is not None and not any(
        isinstance(a, Mapping) and flow3.key_of(a.get("name")) == name for a in doc.get("audits") or ()
    ):
        return None  # the flow names it no longer: there is no run to come
    ended = run.get("ended") or {}
    return {
        "key": f"{AUDIT_KEY}{team}/{name}",
        "team": team,
        "job": False,
        "seat": "audit",
        "object": f"{name} of {team}",
        "pr": None,
        "entry": None,
        "url": "",
        "reason": reason,
        "since": str(run.get("person_since") or ended.get("at") or ""),
        "count": int(run.get("repeats") or 0) + 1,
    }


def notices(
    jobs: Mapping[str, Mapping[str, Any]],
    audits: Mapping[tuple[str, str], Mapping[str, Any]],
    *,
    rows: Iterable[Mapping[str, Any]],
    orders: Iterable[Mapping[str, Any]],
    docs: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """What each job and audit record that waits on the person draws: `{key, job, seat, object, pr, entry, url, reason,
    since, count, team}`, the oldest first (`team` "" for a job a Delete let go). `rows` are the repo's pull requests
    (open and recently merged or closed), `orders` its board's open decided lines (`teamrun.work_orders`) and `docs`
    each team's flow."""
    by_number = {r["number"]: r for r in rows if isinstance(r.get("number"), int)}
    by_key = {key: o for o in orders if (key := stage_job.order_key(o))}
    out = []
    for key, r in jobs.items():
        # one still naming a board line is `retire`'s first: drawn and written at once would say it twice
        if r.get("waits") != "person" or r.get("closed_at") or r.get("person_line"):
            continue
        if got := _job_notice(str(key), r, by_number, by_key):
            out.append(got)
    for (team, name), run in audits.items():
        if got := _audit_notice(team, name, run, docs):
            out.append(got)
    return sorted(out, key=lambda n: (n["since"], n["key"]))


def home_lines(boards: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """`(open, the home's own)` of a repo's board reading, each the eight hex digits of an item: every open item, and
    those of them that are one of the two sentences the home wrote."""
    every: set[str] = set()
    own: set[str] = set()
    for b in boards.get("boards") or []:
        for item in (b.get("items") or []) if isinstance(b, Mapping) else []:
            key = str(item.get("key") or "") if isinstance(item, Mapping) else ""
            if not key.startswith(workorders.PREFIX):
                continue
            line = key[len(workorders.PREFIX) :]
            every.add(line)
            text = str(item.get("text") or "").lstrip("# ")
            if _JOB_LINE.match(text) or _AUDIT_LINE.match(text):
                own.add(line)
    return every, own


def retire(store: StageStore, boards: Mapping[str, Any] | None, close: Callable[[str], None]) -> None:
    """Close the board lines the home wrote before notices, and take `person_line` off the records (§4.4b). Each open
    item that is one of the home's two sentences is closed, and so is one a record names. A record that named a line
    keeps its wait and is drawn as a notice, whether or not the reading still holds that line: one just written can be
    missing from it, so a missing line is never read as the person's close. A line that could not be closed is kept on
    its record and tried again. Nothing is done where the board could not be read."""
    if not isinstance(boards, Mapping) or "error" in boards:
        return
    every, own = home_lines(boards)
    with store.reading():
        jobs, audits = store.seen_jobs(), store.audits()
    named = {str(r.get("person_line")) for r in (*jobs.values(), *audits.values()) if r.get("person_line")}
    failed: set[str] = set()
    for line in sorted(own | (named & every)):
        try:
            close(line)
        except Exception:  # noqa: BLE001 — tried again at the next pass, and a line already closed reads so then
            log.warning("the home's board line %s could not be closed", line, exc_info=True)
            failed.add(line)
    for key in [k for k, r in jobs.items() if r.get("person_line")]:
        with store.locked():
            record = store.job(key)
            line = str((record or {}).get("person_line") or "")
            if not record or not line or line in failed:
                continue
            out = {k: v for k, v in record.items() if k != "person_line"}
            if out.get("waits") == "person" and not out.get("closed_at"):
                out.setdefault("person_reason", _reason(record))
            store.put_job(out, "its board line is retired", again=True)
    for (team, name), found in audits.items():
        if not found.get("person_line"):
            continue
        with store.locked():
            run = store.audit(team, name)
            line = str((run or {}).get("person_line") or "")
            if not run or not line or line in failed:
                continue
            store.put_audit(team, name, {k: v for k, v in run.items() if k != "person_line"}, again=True)


def _waiting(store: StageStore, key: str) -> tuple[Mapping[str, Any], str]:
    """The job record `key` that waits on the person, and why, or `Refused`. Call with the lock held."""
    try:
        record = store.job(key)
    except ValueError:
        record = None
    if not record or record.get("waits") != "person" or record.get("closed_at"):
        raise Refused(f"{key} no longer waits on you")
    return record, _reason(record)


def _own_pr(record: Mapping[str, Any]) -> int | None:
    """The pull request a board answer's job, or a `carry` job, opened. Another pull request's job's is its object,
    which it never lets go."""
    pr = record.get("pr")
    own = record.get("seat") == "board-answers" or record.get("kind") == stage_job.CARRY
    return pr if own and isinstance(pr, int) else None


def offer_again(store: StageStore, key: str, read_pr: Callable[[int], Mapping[str, Any] | None]) -> None:
    """**Offer it again** (§4.5a): the job's wait and counts cleared, so it is offered afresh. A job's alone. A board
    answer's or a `carry` job whose own pull request is no longer open lets go of it
    (`stage_job.let_go`): kept, the next pass would
    send the job straight back. `read_pr` reads that pull request's row, with the lock let go; unread, the press is
    refused."""
    if key.startswith(AUDIT_KEY):
        raise Refused("an audit's next run comes on its clock: there is nothing to offer again")
    with store.locked():
        pr = _own_pr(_waiting(store, key)[0])
    state = None
    if pr is not None:
        state = str((read_pr(pr) or {}).get("state") or "")
        if not state:
            raise Refused(f"pull request #{pr} could not be read: press again once the forge answers")
    with store.locked():
        record, _ = _waiting(store, key)
        if _own_pr(record) != pr:
            raise Refused(f"{key} changed as you pressed: press again")
        out = stage_job.cleared(record)
        store.put_job(
            stage_job.let_go(out) if state not in (None, "open") else out, "the person offered it again", again=True
        )


def dismiss(store: StageStore, key: str, reason: str) -> None:
    """**Dismiss** (§4.5a): kept on the record, standing until the reason changes. `reason` is the one the person read:
    another one now is not dismissed."""
    changed = "it stopped for another reason since you read it"
    if not key.startswith(AUDIT_KEY):
        with store.locked():
            record, now = _waiting(store, key)
            if now != reason:
                raise Refused(changed)
            store.put_job({**record, "dismissed": now}, "the person dismissed its notice", again=True)
        return
    team, slash, name = key.removeprefix(AUDIT_KEY).partition("/")
    with store.locked():
        run = store.audit(team, name) if slash and team and name else None
        if not run or not run.get("person_reason"):
            raise Refused(f"{key} no longer waits on you")
        if run["person_reason"] != reason:
            raise Refused(changed)
        store.put_audit(team, name, {**run, "dismissed": reason}, again=True)


def pr_numbers(jobs: Mapping[str, Mapping[str, Any]]) -> Collection[int]:
    """The pull requests of the jobs that wait on the person, which a pass reads by number: a merged one has left the
    open list, and its notice must see that it did."""
    out = set()
    for r in jobs.values():
        if r.get("waits") != "person" or r.get("closed_at"):
            continue
        for v in (r.get("pr"), r.get("object") if r.get("seat") == "unheld-pull-requests" else None):
            if str(v).isdigit():
                out.add(int(str(v)))
    return sorted(out)
