"""The home's merge of a record marked `merging` (design §4.9c *The merge gate under a flow*, TD-2051).

`run` makes reconcile's `merging` case. The gate and the merge are slow, so neither runs under the store's lock: the
record is read under it, the gate runs, and the record is read again under it before anything is merged or written, so
an `ao stage end` or a person's move that landed meanwhile is never overwritten.

The gate ends one of four ways. It passes, and the home merges; the record then closes by reconcile, once the forge
shows the merge and the ledger reads the entry archived. A cause a session can cure takes the outcome's `refused` move.
A row only a person can cure sends the entry to the person with *Try the merge again*, spending no limit. No reading
leaves the record `merging`, tried again on later passes for an hour, and then goes to the person, spending no limit.
A pull request that conflicts with main is a cause a session can cure, though no row of the gate reads it: `land` reads
the pull request's `mergeable` before it merges and again when the merge fails, and `run` reads `conflicts` in what
`land` returned (TD-3045).

`gate_and_land` makes the two for a repo: the gate's own script on the pull request, then cadence step 5's merge, signed
`Merged-by: shiftlead-home`; the tick's stage pass (`stage_tick`) holds one pair per repo. Every row the gate writes is
sorted as one a session can cure (`SESSION_ROWS`) or one only a person can (`PERSON_ROWS`), and a failed row in neither,
one a later pin adds, is read as the person's, since a limit spent on a cause no session can cure helps nobody.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sessionorc import cadence, reports, sync
from sessionorc.instants import instant
from shiftlead import homes
from shiftlead.stage_acts import Act, Reading, choose
from shiftlead.stage_end import TRY_AGAIN, _answers, _apply, _read_verdict, _stage_or_none, destination
from shiftlead.stage_make import Made, _ask, _back
from shiftlead.stage_start import CHECK_WAITS
from shiftlead.stage_waits import road
from shiftlead.stagerecord import StageStore

NO_READING_FOR = timedelta(hours=1)
PERSON_ROWS = frozenset({"reach", "person"})  # the gate's rows only a person can cure
# The gate's rows a session can cure: the pull request itself, its review, checks, base, ledger and board, the gates
# and sources rows on the ledger, the branch's worktree and push, the repo's deploy check on its head, and the head
# itself, a row the gate writes only when it is run with `--expect`, which the home does not.
SESSION_ROWS = frozenset(
    {"pr", "review", "ci", "base", "ledger", "board", "gates", "sources", "worktree", "pushed", "deploy", "head"}
)
MERGING = Act("reconcile", "merging")
MERGED_BY = "shiftlead-home"  # the squash's `Merged-by:` on a flow's merge, with no model since the home runs none
_STAMP = "%Y-%m-%dT%H:%M:%SZ"
CONFLICT = "the pull request conflicts with main"  # `land`'s answer where gh reads the pull request `CONFLICTING`
# gh's own words for a merge refused on a conflict: GraphQL's, and the hint `gh pr merge` prints
_CONFLICT_SAYS = ("has merge conflicts", "git merge origin/")

Gate = Callable[[int, str], Mapping[str, Any] | None]  # `cadence.check`'s `{verdict, failed}`, or None for no reading
Land = Callable[[int, str], str | None]  # merges that pull request at that head: None, or why it did not
Head = Callable[[int], str | None]  # that pull request's head read by its number now: None, not read open (TD-2772)


def head_of(root: Path | str) -> Head:
    """The repo's `Head`: a pull request read by its number (`reports.pr_state_row`), its head where it reads open."""

    def head(pr: int) -> str | None:
        row = reports.pr_state_row(root, pr)
        if not isinstance(row, Mapping) or row.get("state") != "open":
            return None
        return str(row.get("head") or "") or None

    return head


def head_again(reread: Head | None, pr: int, read: str) -> str | None:
    """The head a merge compares with its record's, when the pass read `read` and that is not the record's: the pull
    request read again by its number now (TD-2772). The pass's reading may predate a push that the stage's end saw
    after it was taken, so a differing head refuses only once read after the record. None: it could not be read open
    again, so the merge has no reading this pass. With no `reread`, the pass's own."""
    if reread is None:
        return read
    try:
        return reread(pr)
    except Exception:  # noqa: BLE001 — a read that cannot run is no reading, whatever it raised
        return None


def conflicts(why: str | None) -> bool:
    """Whether `land`'s answer says the pull request conflicts with main: its own `CONFLICT`, or gh's words for a
    merge refused on a conflict, so a conflict that comes between the read and the merge is read the same."""
    text = (why or "").lower()
    return text.startswith(CONFLICT) or any(say in text for say in _CONFLICT_SAYS)


def call(root: str, host_config: Path | None = None):
    """The `shiftlead.home_calls` entry point's call, as every home call module has one: `gate_and_land`, for the
    lifts pass (`sessionorc.agent_lifts`, TD-3632)."""
    return gate_and_land(root, host_config=host_config)


def gate_and_land(root: Path | str, host_config: Path | str | None = None) -> tuple[Gate, Land]:  # noqa: C901 — TD-3724
    """The repo's real `Gate` and `Land`. The gate's script runs on the pull request then and there, and what it passed
    is kept for the merge: the head, and the trailers where the pinned tree composes the squash. `land` merges only a
    head the gate passed, at that head, and a composed squash only where it was composed for that head. A pin that
    composes none merges bare, as the sync pass does. A gate that cannot say whether the tree composes raises, which
    `run` reads as no reading. `land` reads the pull request's `mergeable` before it merges and again when the merge
    fails: `CONFLICTING` is `CONFLICT`, and `UNKNOWN` or no read merges, or keeps the merge's own answer.
    `host_config` is the home's `host-log.toml`, handed to the merge check for a gate sweep's lifts (§4.4, the pass
    in `sessionorc.agent_lifts`); only a pin with that verdict takes the option."""
    extra = {} if host_config is None else {"host_config": host_config}
    passed: dict[int, tuple[str, str | None]] = {}

    def gate(pr: int, head: str) -> Mapping[str, Any] | None:
        passed.pop(pr, None)
        composes, why = cadence.composes(root)
        if composes is None:
            raise RuntimeError(why or "whether the tree composes the squash could not be read")
        if not composes:
            got = cadence.check(root, pr, sync.GATE_TIMEOUT, **extra)
            if got is not None and got.get("verdict") == "pass":
                passed[pr] = (head, None)
            return got
        with tempfile.TemporaryDirectory(prefix="stage-merge-") as d:
            file = Path(d) / "gate"
            got = cadence.check(root, pr, sync.GATE_TIMEOUT, trailers=file, **extra)
            if got is not None and got.get("verdict") == "pass":
                passed[pr] = (head, file.read_text(encoding="utf-8"))  # a pass with no trailers raises: no reading
            return got

    def land(pr: int, head: str) -> str | None:
        got = passed.pop(pr, None)
        if got is None or got[0] != head:
            return "the gate has not passed this head"
        if sync.mergeable(root, pr) == "CONFLICTING":
            return CONFLICT
        why = merge(pr, head, got[1])
        if why and not conflicts(why) and sync.mergeable(root, pr) == "CONFLICTING":
            return CONFLICT
        return why

    def merge(pr: int, head: str, trailers: str | None) -> str | None:
        if trailers is None:
            return sync.merge(root, pr, head)
        with tempfile.TemporaryDirectory(prefix="stage-merge-") as d:
            out = Path(d)
            (out / "gate").write_text(trailers, encoding="utf-8")
            if why := sync.compose(root, pr, out, merged_by=MERGED_BY):
                return why
            try:
                sha = (out / "sha").read_text(encoding="utf-8").strip()
                subject = (out / "subject").read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as e:
                return f"the composed squash could not be read: {e}"
            if sha != head:
                return f"the squash was composed for {sha[:12]}, not the head the gate passed"
            return sync.merge(root, pr, head, subject=subject, body_file=out / "body")

    return gate, land


def _current(store: StageStore, tid: str, head: str | None) -> dict[str, Any] | None:
    """The record, if it still waits on this merge of this head. Call with the lock held."""
    record = store.entry(tid)
    if record is None or record.get("waits") != "merging" or record.get("closed_at"):
        return None
    return record if (record.get("merging") or {}).get("head") == head else None


def _to_person(
    store: StageStore, record: dict[str, Any], s: Reading, doc: dict[str, Any], person: str, context: str, case: str
) -> Made:
    """The merge gate's question to the person, its `ask` row's reason `case`; a `merging` record holds no holder, so
    the row carries no `run` (§4.9c *A question the home asks is a row*)."""
    ask = "The merge of this entry needs you, what next?"
    answers = {TRY_AGAIN: {"merge": True}, **_back(record, doc)}
    return _ask(store, record, s, person, ask, context, answers, case, None, doc)


def _no_reading(
    store: StageStore,
    tid: str,
    head: str | None,
    s: Reading,
    doc: dict[str, Any],
    person: str,
    why: str,
    now: datetime,
) -> Made:
    """The record stays `merging` and the first such pass is stamped; an hour on, the entry goes to the person."""
    with store.locked():
        record = _current(store, tid, head)
        if record is None:
            return Made(False, "the record moved while the gate ran")
        merging = record["merging"]
        since = merging.get("unread_since")
        if not since:
            merging["unread_since"] = now.strftime(_STAMP)
            store.put_entry(record, f"merging: no reading yet ({why})", again=True)
            return Made(False, why)
        # a stamp nobody can read must not keep the record here for good
        began = instant(since) or now - NO_READING_FOR
        if now - began < NO_READING_FOR:
            return Made(False, why)
        context = f"The merge gate gave no reading for an hour: {why}."
        return _to_person(store, record, s, doc, person, context, "merge-unread")


def _refused(
    store: StageStore,
    tid: str,
    head: str | None,
    s: Reading,
    doc: dict[str, Any],
    person: str,
    why: str,
) -> Made:
    """A cause a session can cure: the outcome's `refused` move, with a limit counted as any move's. `doc` is the flow
    the team runs now, so after a switch the move is the **new** flow's; where that flow lacks the record's stage, by
    key or by kind (`s.stage_known`, the reading a switch's reconcile takes), the entry goes to the person (§4.9d *A
    record marked `merging` is not touched*)."""
    with store.locked():
        record = _current(store, tid, head)
        if record is None:
            return Made(False, "the record moved while the gate ran")
        merging = record["merging"]
        key, outcome = str(merging.get("stage") or record["stage"]), str(merging.get("outcome") or "")
        stage = _stage_or_none(doc, key) if s.stage_known else None
        if stage is None:
            return _to_person(store, record, s, doc, person, f"The merge was refused: {why}.", "merge-stage-gone")
        move = destination(stage, outcome, doc)
        # a read check came by the road of `work-pushed` (§4.9c), an unread one straight to merge
        if outcome == CHECK_WAITS and _read_verdict(record, record["pr"]):
            move = road(doc, stage)
        raw = move.get("refused", "person")
        where = destination({"refused": raw}, "refused")
        if where["to"] == "person":
            context = f"The merge was refused: {why}."
            ask = "The merge of this entry was refused, what next?"
            answers = _answers(stage, key, "refused", where, False)
            return _ask(store, record, s, person, ask, context, answers, "merge-refused", None, doc)
        record.update(waits=None, merging=None)
        flags = {"live_check": s.live_check, "design": s.design}
        _apply(store, record, doc, stage, key, "refused", why, where, head, person, "home", **flags)
        return Made(True)


def another_homes(store: StageStore, record: Mapping[str, Any]) -> bool:
    """Whether the record's team is another home's now, or nobody's (§4.4c): such a record is not merged here. Nothing
    is read where no other home is listed."""
    return store.beside() and homes.not_mine(store.home, homes.read(store))(record.get("team"))


def run(  # noqa: C901 — TD-3724
    store: StageStore,
    tid: str,
    act: Act,
    s: Reading,
    doc: dict[str, Any],
    person: str,
    gate: Gate,
    land: Land,
    now: datetime | None = None,
    reread: Head | None = None,
) -> Made:
    """Run the gate on the record's head and take the one way it ended. A head the pass read that is not the record's
    is read again by its number (`reread`, `head_again`) before it refuses the merge."""
    at = now or datetime.now(UTC)
    with store.locked():
        record = store.entry(tid)
        if act != MERGING or record is None or choose(record, s) != act:
            return Made(False, "the record moved since it was read")
        pr, head = record.get("pr"), (record.get("merging") or {}).get("head")

    def unread(why: str) -> Made:
        return _no_reading(store, tid, head, s, doc, person, why, at)

    if not pr or not head:
        return unread("the record names no pull request or head to merge")
    if not s.head:
        return unread("the pull request's head was not read")
    if s.head != head:
        now_head = head_again(reread, int(pr), s.head)
        if not now_head:
            return unread("the pull request's head was not read again after the record's")
        if now_head != head:
            why = f"the head is {now_head[:12]}, not the one the verdict read"
            return _refused(store, tid, head, s, doc, person, why)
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
                record = _current(store, tid, head)
                if record is None:
                    return Made(False, "the record moved while the gate ran")
                context = f"The merge gate failed on {rows}, which needs a person."
                return _to_person(store, record, s, doc, person, context, "merge-person")
        return _refused(store, tid, head, s, doc, person, f"the merge gate failed on {rows}")
    if verdict != "pass":
        return unread("the merge gate gave no reading")
    if store.beside():
        store.ask()  # asked once more just before it merges (§4.4c), outside the span, inside which nothing asks
    with store.locked():
        record = _current(store, tid, head)
        if record is None:
            return Made(False, "the record moved while the gate ran")
        if another_homes(store, record):
            return Made(False, "the record is no longer this home's")
    try:
        why = land(int(pr), str(head))
    except Exception as e:  # noqa: BLE001 — a merge that cannot run leaves the record to be tried again
        why = f"the merge could not run: {e}"
    if why and conflicts(why):
        return _refused(store, tid, head, s, doc, person, CONFLICT)
    return unread(why) if why else Made(True)
