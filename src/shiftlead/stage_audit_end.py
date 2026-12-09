"""`ao stage end` from an audit's session (design §4.9c *Audits start on a clock*, the outcome table; §4.7; TD-2053).

An audit run's session holds the run's lease, `audit:<team>/<audit>` (`stage_audit.lease_ref`), not an entry, and ends
the run with `findings-filed`, `nothing-found` or `other`. Each is checked as §4.9c's table says (`stage_audit.
end_refusal`): `findings-filed` names at least one entry, and each entry it names was **filed in this run** — its id
was handed out by the home (`ao td reserve`, the `given` records of `ids.json`) to the run's holder at or after the
run started; `nothing-found` and `other` give a reason. Accepted, the run record is written as finished
(`stage_audit.finished`): no holder, its start and base standing, so its next clock runs from them. An `other` first
adds the home's one plain board line naming the audit and the run (`line_text`, a `Due:` and no detail block); it
offers no answers, and closing it does nothing more. A call repeated by the session that ended the run is answered with
where it went.

`stage_end.call` routes an audit's reference here, and the host agent's `stage_end` takes an audit run's lease as a
session's lane and releases its claim once the end is written (`sessionorc.agent_stage`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from shiftlead import stage_audit
from shiftlead.stage_audit import LEASE_PREFIX
from shiftlead.stage_end import CLOSED_UNMERGED, NOT_RECORDED, PR_JOB_ALONE, Refused
from shiftlead.stagerecord import StageStore

log = logging.getLogger(__name__)
TID = re.compile(r"\bTD-[1-9]\d*\b")
DONE = "done"  # where `findings-filed` and `nothing-found` take the run (§4.9c: both finish it, as `done`)
PERSON = "person"  # where `other` takes it: the home's board line


def is_ref(ref: str) -> bool:
    """Whether `ref` is an audit run's lease, the one its session holds."""
    return split_ref(ref) is not None


def split_ref(ref: str) -> tuple[str, str] | None:
    """`(team, audit's key)` of an audit run's lease `audit:<team>/<audit>`, or None."""
    if not (ref or "").startswith(LEASE_PREFIX):
        return None
    team, slash, key = ref[len(LEASE_PREFIX) :].partition("/")
    return (team, key) if slash and team and key and "/" not in key else None


def named(reason: str) -> list[str]:
    """The entries a `findings-filed` reason names, in order, each once."""
    return list(dict.fromkeys(TID.findall(reason or "")))


def _at(value: Any) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def _bare(address: str) -> str:
    """A session's id with no `@<host>`: the id service records its caller as the call reached the home, which may
    name a node's session bare where its holder is written `<id>@<node>`."""
    return address.partition("@")[0]


def filed_in_run(given: Iterable[Mapping[str, Any]], holder: str, started_at: Any) -> set[str]:
    """The ids the home handed out to `holder` (by its bare id) at or after `started_at`: the entries the run could
    have filed."""
    start = _at(started_at)
    if start is None:
        return set()
    out, bare = set(), _bare(holder)
    for g in given:
        at = _at(g.get("at"))
        if _bare(str(g.get("by") or "")) == bare and at is not None and at >= start and g.get("id"):
            out.add(str(g["id"]))
    return out


def filing_refusal(outcome: str, filed: Sequence[str], filing: int | None, cap: int | None) -> str | None:
    """Why `--filing` does not go with the end (§4.9c *Findings that share a cause share an entry*, TD-3038), or None:
    it is `findings-filed`'s alone, under `batch:` alone, and there it goes with an entry named, and an entry named
    with it."""
    if filing is not None and outcome != "findings-filed":
        return "`--filing` goes with `findings-filed` alone"
    if outcome != "findings-filed":
        return None
    if filing is not None and cap is None:
        return "`--filing` is for an audit with `batch:`; this audit files as before, with no filing pull request"
    if cap is None:
        return None
    if filing is not None and not filed:
        return (
            "`--filing` goes with an entry named: name each entry the filing pull request adds in `--reason` "
            "(`TD-n`, …); a run whose every finding is wording ends with its fix pull request alone"
        )
    if filed and filing is None:
        return (
            "under `batch:` `findings-filed` names its filing pull request: `ao stage end findings-filed --filing <n> "
            '--reason "<the ids>"`, the pull request open and adding each entry named'
        )
    return None


def line_text(team: str, audit: str, run: Mapping[str, Any], reason: str) -> str:
    """The home's plain board line for an audit's `other`: the audit, the run (by its start) and the reason."""
    started = str(run.get("started_at") or "").replace("T", " ").removesuffix("Z")
    when = f" started {started} UTC" if started else ""
    return f"The audit {audit} of team {team} stopped in its run{when}: {reason}. Its next run comes on its clock."


def other_line(
    owner: str,
    key: str,
    run: Mapping[str, Any],
    reason: str,
    line: Callable[[str], str | None],
    line_open: Callable[[str], bool | None] | None = None,
    close: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    """The board-line fields an `other` of `reason` writes on the record (§4.9c *A repeat adds no line*, TD-3040), the
    line written first where one is due: a repeat of the open line's reason writes none and counts itself
    (`repeats`); another reason closes the open line and writes its own, `repeats` at 0. Raises `Refused` where the
    line could not be written, nothing changed."""
    held = str(run.get("person_line") or "")
    is_open = None
    if held and line_open is not None:
        try:
            is_open = line_open(held)
        except Exception:  # noqa: BLE001 — unread: an open line is kept rather than a second written
            is_open = None
    how, fields = stage_audit.person_fields(run, reason, is_open)
    if how == "repeat":
        return fields
    try:
        got = line(line_text(owner, key, run, reason))
    except Exception as e:  # noqa: BLE001 — nothing is written, and the caller tries again
        raise Refused(f"the home's board line could not be written ({e}): try again") from None
    if not got:
        raise Refused("the home's board line could not be written: try again")
    if how == "replace" and close is not None:
        try:
            close(held, f"the audit {key} stopped again for another reason (board:{got})")
        except Exception:  # noqa: BLE001 — a line not closed is the person's to close; the newest names the failure
            log.exception("the audit %s/%s's earlier board line %s could not be closed", owner, key, held)
    return {**fields, "person_line": got}


def end_other(
    store: StageStore,
    owner: str,
    key: str,
    run: Mapping[str, Any],
    reason: str,
    line: Callable[[str], str | None],
    line_open: Callable[[str], bool | None] | None = None,
    close: Callable[[str, str], Any] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any] | None:
    """End a run under measure `other` before any session starts (§4.9c *The run ends `other` before any session
    starts*, TD-3040), with the home's board line by the repeat rule (`other_line`): only where the record is still
    `run`'s measure, unheld and not ended. Returns the record as written, or None."""
    with store.locked():
        cur = store.audit(owner, key)
        if not stage_audit.same_measure(cur, run) or not cur or cur.get("holder") or cur.get("ended"):
            return None
        person = other_line(owner, key, cur, reason, line, line_open, close)
        out = stage_audit.finished(
            cur,
            "other",
            reason,
            now(),
            line=str(person.get("person_line") or cur.get("person_line") or "") or None,
            person=person,
        )
        out["measure"] = "ended"
        store.put_audit(owner, key, out)
    return out


def coverage_reading(
    outcome: str,
    waive: str | None,
    run: Mapping[str, Any],
    measures: bool,
    waive_max: int,
    read: Callable[[], tuple[list[str], set[str], str | None] | None] | None,
) -> tuple[str | None, list[str]]:
    """Why the end is refused under `coverage:` (§4.9c *Coverage*, TD-3040), and the waivers' lines it keeps.
    `read()` gives the findings' `<where>`s (the run's named entries', the entries open at the default branch's head
    and those a `filing` job's pull request adds), the tools a `coverage goal` entry names, and the filing pull
    request's body (None: no filing); None where they could not be read."""
    if waive is not None and outcome != "findings-filed":
        return "`--waive` goes with `findings-filed` alone: the filing pull request's fact-check reads every waiver", []
    if waive is not None and not measures:
        return "`--waive` is for an audit with `coverage:`", []
    if not measures or outcome not in stage_audit.READ:
        return None, []
    from shiftlead import coverage as cov
    from shiftlead.stage_audit_measure import result_of

    result = result_of(run)
    if result is None:
        return "the run's coverage result could not be read on the home: try again", []
    waived, bad = cov.waivers(waive or "")
    if bad:
        return bad, []
    got = read() if read is not None else None
    if got is None:
        return "the findings could not be read: try again", []
    wheres, goals, body = got
    if why := cov.end_problem(result, wheres, waived, waive_max, goals):
        return why, []
    said = [f"{p}:{a}{'-' + str(b) if b != a else ''} — {r}" for p, a, b, r in waived]
    if said:
        flat = " ".join((body or "").split())
        if "Waived:" not in (body or ""):
            return "the filing pull request's body lists the waivers under `Waived:`, for its fact-check", []
        if missing := [w for w in said if w.split(" — ")[0] not in flat]:
            return f"the filing pull request's body does not list the waiver {missing[0]} under `Waived:`", []
    return None, said


def end_audit(
    store: StageStore,
    ref: str,
    caller: str,
    outcome: str,
    reason: str,
    *,
    team: str | None,
    given: Callable[[], Iterable[Mapping[str, Any]]],
    line: Callable[[str], str | None],
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    leased: bool = False,
    filing: int | None = None,
    cap: Callable[[str, str], int | None] = lambda _team, _key: None,
    check_filing: Callable[[Sequence[str], int, Mapping[str, Any], int], tuple[str | None, str]] | None = None,
    waive: str | None = None,
    coverage_of: Callable[[str, str], tuple[bool, int]] = lambda _team, _key: (False, 0),
    read_findings: Callable[[Sequence[str], int | None, str | None], Any] | None = None,
    line_open: Callable[[str], bool | None] | None = None,
    close_line: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    """Check an audit session's `outcome` and write the run's end: `{entry, outcome, went, repeat}`, `entry` the run's
    lease, or `Refused` with nothing written. `team` is the calling session's; `given()` the home's handed-out ids of
    the repo (`ids.json`'s `given`); `line(text)` writes the home's plain board line and returns its id. The line is
    written before the record, so a record that then fails to be written leaves a line the retry writes again.

    `filing` is `--filing <n>`; `cap(team, key)` the audit's `batch:` cap (None: no `batch:`); `check_filing(named,
    n, run, cap)` reads the filing pull request and returns `(why it is refused or None, the head it read)`
    (`stage_audit_filing.refusal`, TD-3038).

    `waive` is the text of `--waive <file>`; `coverage_of(team, key)` whether the audit has `coverage:` and its
    `waive-max`; `read_findings(named, filing, filing_head)` the findings the coverage check reads
    (`coverage_reading`). `line_open(id)` and `close_line(id, why)` read and close the home's board line, so an
    `other` of the same reason adds none (`other_line`, TD-3040)."""
    if outcome == CLOSED_UNMERGED:
        raise Refused(PR_JOB_ALONE)
    parts = split_ref(ref)
    if parts is None:
        raise Refused(f"{ref} is no audit run's reference")
    owner, key = parts
    if team is not None and owner != team:
        raise Refused(f"{ref} is an audit of team {owner}, not of {team}")
    said = " ".join((reason or "").split())
    with store.locked():
        run = store.audit(owner, key)
        if run is None:
            raise Refused(NOT_RECORDED if leased else f"{ref} has no run record")
        ended = run.get("ended") or {}
        if run.get("holder") != caller:
            if not run.get("holder") and ended.get("by") == caller and ended.get("outcome") == outcome:
                went = PERSON if outcome == "other" else DONE
                return {"entry": ref, "outcome": outcome, "went": went, "repeat": True}
            if leased and not run.get("holder"):  # a run being started: its record is still to be written (§4.9c)
                raise Refused(NOT_RECORDED)
            raise Refused("this run is not yours" if run.get("holder") else "the run is over")
        filed = named(said) if outcome == "findings-filed" else []
        batch = cap(owner, key)
        if refused := filing_refusal(outcome, filed, filing, batch):
            raise Refused(refused)
        if refused := stage_audit.end_refusal(outcome, said, filed):
            raise Refused(refused)
        if filed:
            mine = filed_in_run(given(), caller, run.get("started_at"))
            if stray := [t for t in filed if t not in mine]:
                raise Refused(
                    f"{', '.join(stray)} {'was' if len(stray) == 1 else 'were'} not filed in this run: name only the "
                    "entries whose ids `ao td reserve` gave you since the run started"
                )
        head = None
        if filing is not None and batch is not None:
            if check_filing is None:
                raise Refused("the filing pull request could not be read: try again")
            why, head = check_filing(filed, filing, run, batch)
            if why:
                raise Refused(why)
        measures, waive_max = coverage_of(owner, key)
        why, waived = coverage_reading(
            outcome,
            waive,
            run,
            measures,
            waive_max,
            (lambda: read_findings(filed, filing, head)) if read_findings is not None else None,
        )
        if why:
            raise Refused(why)
        person = None
        if outcome == "other":
            person = other_line(owner, key, run, said, line, line_open, close_line)
        store.put_audit(
            owner,
            key,
            stage_audit.finished(
                run,
                outcome,
                said,
                now(),
                by=caller,
                line=str((person or {}).get("person_line") or run.get("person_line") or "") or None if person else None,
                filing=filing if head else None,
                filing_head=head,
                person=person,
                waived=waived,
            ),
        )
    return {"entry": ref, "outcome": outcome, "went": PERSON if outcome == "other" else DONE, "repeat": False}
