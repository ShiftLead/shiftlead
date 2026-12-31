"""The home's merge of a job marked `merging` (design §4.9d *How each one runs*, §4.9c *The merge gate under a flow*,
TD-2053).

A job whose `work-pushed` the flow sends to `merge` waits `merging` with its pull request's head (`stage_job_end`). Its
merge is an entry's (`stage_merge`): the repo's gate runs on that head outside the store's lock, and the record is read
again under it before anything is merged or written. The gate ends one of four ways:

- it passes, and the home merges; the record stays `merging` until Reconcile reads its object gone (the pull request
  nobody held merged, or a board answer's line archived by its pull request) and closes it;
- a cause a session can cure, the pull request conflicting with main among them (read by `land`, not by a gate row,
  TD-3045), takes the `refused` move of the outcome that sent the job to merge, from the stage that
  gave it (the job stage's `work-pushed`, or a review stage's `ship`), counted as any move's: back to
  the job's own stage, where the seat's next pass starts a fresh job session told the failing rows, or to a review
  stage; anywhere else, a limit or the cap reached, the job goes to the person;
- a row only a person can cure sends the job to the person, spending no limit: they merge by hand, which ends the job,
  or press **Offer it again** on its notice, which starts it afresh;
- no reading leaves the record `merging`, tried again on later passes for an hour, and then sends it to the person.

A job goes to the person as any job does: the record keeps why and waits, and its notice is drawn from it (§4.4b).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from sessionorc.instants import instant
from shiftlead import flow3, stage_job
from shiftlead.stage_end import destination
from shiftlead.stage_job_end import _stage, _where
from shiftlead.stage_job_start import job_stage
from shiftlead.stage_make import Made
from shiftlead.stage_merge import (
    _STAMP,
    CONFLICT,
    NO_READING_FOR,
    SESSION_ROWS,
    Gate,
    Head,
    Land,
    another_homes,
    conflicts,
    head_again,
)
from shiftlead.stagerecord import StageStore, _now


def merging(store: StageStore) -> list[str]:
    """The keys of the open job records that wait on the home's merge, in key order."""
    return sorted(
        str(k)
        for k, r in store.seen_jobs().items()
        if isinstance(r, Mapping) and not r.get("closed_at") and r.get("waits") == "merging"
    )


def _current(store: StageStore, key: str, head: str | None) -> dict[str, Any] | None:
    """The record, if it still waits on this merge of this head. Call with the lock held."""
    record = store.job(key)
    if record is None or record.get("waits") != "merging" or record.get("closed_at"):
        return None
    return dict(record) if (record.get("merging") or {}).get("head") == head else None


def _to_person(store: StageStore, record: dict[str, Any], reason: str) -> Made:
    """The job waits on the person, its merge given up: why kept on the record (§4.4b)."""
    merging = record.get("merging") or {}
    step = {
        "from": merging.get("stage") or record.get("stage"),
        "outcome": "refused",
        "reason": reason,
        "by": "home",
        "to": "person",
        "head": merging.get("head"),
        "at": _now(),
    }
    history = [*(record.get("history") or []), step]
    waiting = stage_job.to_person({**record, "merging": None, "history": history}, reason)
    store.put_job(waiting, f"merging: to the person ({reason})", again=True)
    return Made(True)


def _no_reading(store: StageStore, key: str, head: str | None, why: str, now: datetime) -> Made:
    """The record stays `merging` and the first such pass is stamped; an hour on, the job goes to the person."""
    with store.locked():
        record = _current(store, key, head)
        if record is None:
            return Made(False, "the record moved while the gate ran")
        merging = dict(record["merging"])
        since = merging.get("unread_since")
        if not since:
            merging["unread_since"] = now.strftime(_STAMP)
            store.put_job({**record, "merging": merging}, f"merging: no reading yet ({why})", again=True)
            return Made(False, why)
        # a stamp nobody can read must not keep the record here for good
        began = instant(since) or now - NO_READING_FOR
        if now - began < NO_READING_FOR:
            return Made(False, why)
        return _to_person(store, record, f"the merge gate gave no reading for an hour: {why}")


def _refused(store: StageStore, key: str, head: str | None, doc: Mapping[str, Any], why: str) -> Made:
    """A cause a session can cure: the `refused` move of the outcome and stage `merging` names (the job stage's
    `work-pushed`, or a review stage's `ship`), its limit and the flow's cap
    counted as any move's. A destination a job never goes to, `merge` among them, is the person's. An audit's fix job
    goes to the job's own stage in place of that destination, counted against the same limit (§4.9c *An audit may fix
    the docs itself*, TD-3039)."""
    with store.locked():
        record = _current(store, key, head)
        if record is None:
            return Made(False, "the record moved while the gate ran")
        here = job_stage(doc)
        merging = record.get("merging") or {}
        at = str(merging.get("stage") or here or "")  # the stage whose outcome sent the job to merge
        stage = _stage(doc, at) if here is not None else None
        if here is None or stage is None:
            return _to_person(store, record, f"the merge was refused: {why}")
        outcome = str(merging.get("outcome") or "work-pushed")
        raw = destination(stage, outcome).get("refused", "person")
        where = destination({"refused": raw}, "refused")
        fix = record.get("kind") == stage_job.FIX
        went = here if fix else _where(doc, here, str(where["to"]))
        if went in ("person", "merge"):
            return _to_person(store, record, f"the merge was refused: {why}")
        count, counts = f"{at}:refused", dict(record.get("counts") or {})
        limit, cap = where.get("limit"), doc.get("max-moves", flow3.MAX_MOVES)
        if limit is not None and int(counts.get(count, 0)) >= int(limit):
            return _to_person(store, record, f"the merge was refused ({why}), and refused reached its limit")
        if int(record.get("moves") or 0) >= int(cap):
            return _to_person(store, record, f"the merge was refused ({why}), and the job reached the flow's cap")
        counts[count] = int(counts.get(count, 0)) + 1
        step = {"from": at, "outcome": "refused", "reason": why, "by": "home", "to": went, "head": head, "at": _now()}
        store.put_job(
            {
                **record,
                "counts": counts,
                "moves": int(record.get("moves") or 0) + 1,
                "history": [*(record.get("history") or []), step],
                "waits": None,
                "merging": None,
                "holder": None,
                "stage": went,
                "entered_at": _now(),
                "offers": 0,
            },
            f"merging: refused, to {went}",
            again=True,
        )
        return Made(True)


def run(  # noqa: C901 — TD-3724
    store: StageStore,
    key: str,
    head_now: str | None,
    doc: Mapping[str, Any],
    gate: Gate,
    land: Land,
    now: datetime | None = None,
    *,
    shut: bool = False,
    reread: Head | None = None,
    begun: Callable[[int], str | None] = lambda _number: None,
) -> Made:
    """Run the gate on the job's head and take the one way it ended. `head_now` is its pull request's head as the
    pass read it (None: not read), and `doc` the flow of the job's team. `shut`: the pass read its pull request merged
    or closed, so no gate runs and the record stays `merging` until Reconcile reads its object gone (TD-2579), the
    hour's bound of no reading sending it to the person should that never come. A `head_now` that is not the
    record's is read again by its number (`reread`, `head_again`, TD-2772) before it refuses the merge. `begun(pr)`,
    asked once the gate passes, is why an audit's filing pull request is not to be merged (§4.9c *A later run adds to
    an open entry in place of filing another*, TD-4408): a refusal a session cures; a raise is no reading."""
    at = now or datetime.now(UTC)
    with store.locked():
        record = store.job(key)
        if record is None or record.get("closed_at") or record.get("waits") != "merging":
            return Made(False, "the record moved since it was read")
        pr, head = record.get("pr"), (record.get("merging") or {}).get("head")

    def unread(why: str) -> Made:
        return _no_reading(store, key, head, why, at)

    if not pr or not head:
        return unread("the record names no pull request or head to merge")
    if shut:
        return unread("its pull request is no longer open, and its object has not yet read gone")
    if not head_now:
        return unread("the pull request's head was not read")
    if head_now != head:
        head_now = head_again(reread, int(pr), head_now)
        if not head_now:
            return unread("the pull request's head was not read again after the record's")
        if head_now != head:
            return _refused(store, key, head, doc, f"the head is {head_now[:12]}, not the one the job pushed")
    try:
        got = gate(int(pr), str(head))
    except Exception as e:  # noqa: BLE001 — a gate that cannot run is no reading, whatever it raised
        return unread(f"the gate could not run: {e}")
    verdict = (got or {}).get("verdict")
    if verdict == "fail":
        failed = [str(row) for row in (got or {}).get("failed") or []]
        rows = ", ".join(failed) or "a row"
        if not failed or not SESSION_ROWS.issuperset(failed):  # a person's row, or one no list sorts
            with store.locked():
                record = _current(store, key, head)
                if record is None:
                    return Made(False, "the record moved while the gate ran")
                return _to_person(store, record, f"the merge gate failed on {rows}, which needs a person")
        return _refused(store, key, head, doc, f"the merge gate failed on {rows}")
    if verdict != "pass":
        return unread("the merge gate gave no reading")
    try:
        taken_up = begun(int(pr))
    except Exception as e:  # noqa: BLE001 — a ledger or a forge not read is no reading, whatever it raised
        return unread(f"whether its entries can still be added to could not be read: {e}")
    if taken_up:
        return _refused(store, key, head, doc, taken_up)
    if store.beside():
        store.ask()  # asked once more just before it merges (§4.4c), outside the span, inside which nothing asks
    with store.locked():
        record = _current(store, key, head)
        if record is None:
            return Made(False, "the record moved while the gate ran")
        if another_homes(store, record):
            return Made(False, "the record is no longer this home's")
    try:
        why = land(int(pr), str(head))
    except Exception as e:  # noqa: BLE001 — a merge that cannot run leaves the record to be tried again
        why = f"the merge could not run: {e}"
    if why and conflicts(why):
        return _refused(store, key, head, doc, CONFLICT)
    return unread(why) if why else Made(True)
