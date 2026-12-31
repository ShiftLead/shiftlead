"""`ao stage end` from an audit's session (design §4.9c *Audits start on a clock*, the outcome table; §4.7; TD-2053).

An audit run's session holds the run's lease, `audit:<team>/<audit>` (`stage_audit.lease_ref`), not an entry, and ends
the run with `findings-filed`, `nothing-found` or `other`. Each is checked as §4.9c's table says (`stage_audit.
end_refusal`): `findings-filed` names at least one entry, and each entry it names was **filed in this run** — its id
was handed out by the home (`ao td reserve`, the `given` records of `ids.json`) to the run's holder at or after the
run started; `nothing-found` and `other` give a reason. Accepted, the run record is written as finished
(`stage_audit.finished`): no holder, its start and base standing, so its next clock runs from them. An `other` keeps
why on the record, from which its notice is drawn (§4.4b); nothing is written in a repo. A call repeated by the
session that ended the run is answered with
where it went.

**A fix pull request** (§4.9c *An audit may fix the docs itself*, TD-3039): an audit whose flow gives it `fixes:` may
end `findings-filed --fix-pr <n>`, the pull request checked as a job's `work-pushed` is (`fix_refusal`): open on this
repo, from the run's fix branch (`stage_audit.fix_branch`), at the worktree's head, named by no open stage or job
record, every file it changes one `fixes:`' `paths` take, its precheck green. While a pull request is open from the
run's fix branch, `findings-filed` without `--fix-pr` and `nothing-found` are refused, naming it, and `other` closes it.
Accepted, the home writes the fix's job record (`fix_job`, `pr-<n>`, `kind: fix`), standing in the review stage
`fixes:` names, in the same commit as the run's end, which keeps `fix_pr` and adds it to `handed`.

`stage_end.call` routes an audit's reference here, and the host agent's `stage_end` takes an audit run's lease as a
session's lane and releases its claim once the end is written (`sessionorc.agent_stage`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sessionorc import entryid
from sessionorc.instants import instant
from shiftlead import audit_globs, flow3, stage_audit, stage_job
from shiftlead.stage_audit import LEASE_PREFIX
from shiftlead.stage_end import CLOSED_UNMERGED, NOT_RECORDED, PR_JOB_ALONE, PullRequest, Refused, not_ours
from shiftlead.stagerecord import StageStore

log = logging.getLogger(__name__)
DONE = "done"  # where `findings-filed` and `nothing-found` take the run (§4.9c: both finish it, as `done`)
PERSON = "person"  # where `other` takes it: the person's notice


def is_ref(ref: str) -> bool:
    """Whether `ref` is an audit run's lease, the one its session holds."""
    return split_ref(ref) is not None


def split_ref(ref: str) -> tuple[str, str] | None:
    """`(team, audit's key)` of an audit run's lease `audit:<team>/<audit>`, or None."""
    if not (ref or "").startswith(LEASE_PREFIX):
        return None
    team, slash, key = ref[len(LEASE_PREFIX) :].partition("/")
    return (team, key) if slash and team and key and "/" not in key else None


def named(reason: str, repo: str = "") -> list[str]:
    """The entries a `findings-filed` reason names, in order, each once: a bare id read by `repo`'s prefixes."""
    found = re.findall(rf"\b{entryid.bare(entryid.prefixes_of(repo))}\b", reason or "")
    return list(dict.fromkeys(t for t in found if not t.partition("-")[2].startswith("0")))


def _bare(address: str) -> str:
    """A session's id with no `@<host>`: the id service records its caller as the call reached the home, which may
    name a node's session bare where its holder is written `<id>@<node>`."""
    return address.partition("@")[0]


def filed_in_run(given: Iterable[Mapping[str, Any]], holder: str, started_at: Any) -> set[str]:
    """The ids the home handed out to `holder` (by its bare id) at or after `started_at`: the entries the run could
    have filed."""
    start = instant(started_at)
    if start is None:
        return set()
    out, bare = set(), _bare(holder)
    for g in given:
        at = instant(g.get("at"))
        if _bare(str(g.get("by") or "")) == bare and at is not None and at >= start and g.get("id"):
            out.add(str(g["id"]))
    return out


def filing_refusal(
    outcome: str, filed: Sequence[str], filing: int | None, cap: flow3.Batch | None, listed: int | None = None
) -> str | None:
    """Why `--filing` does not go with the end (§4.9c *Findings worked together share an entry*, TD-3038), or None:
    it is `findings-filed`'s alone, under `batch:` or `list:` alone (`listed`, the audit's `list:`), and there it goes
    with an entry named, and an entry named with it; under `list:` always, its list being the one entry (TD-3645)."""
    if filing is not None and outcome != "findings-filed":
        return "`--filing` goes with `findings-filed` alone"
    if outcome != "findings-filed":
        return None
    if listed is not None:
        if filing is None or len(filed) != 1:
            return (
                "under `list:` `findings-filed` names its one entry and its filing pull request: `ao stage end "
                'findings-filed --filing <n> --reason "TD-n"`, the pull request open and adding that entry alone'
            )
        return None
    if filing is not None and cap is None:
        return (
            "`--filing` is for an audit with `batch:` or `list:`; this audit files as before, "
            "with no filing pull request"
        )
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


def _open_fix(facts: Any, branch: str) -> PullRequest | None:
    """The pull request open on this repo from the run's fix branch, or None (none, or no forge to ask)."""
    if facts is None:
        return None
    pr = facts.pull_request(branch, None)
    return pr if pr is not None and not pr.fork and pr.state == "OPEN" and pr.branch == branch else None


def end_other(
    store: StageStore,
    owner: str,
    key: str,
    run: Mapping[str, Any],
    reason: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any] | None:
    """End a run under measure `other` before any session starts (§4.9c *The run ends `other` before any session
    starts*, TD-3040), with its notice by the repeat rule (`stage_audit.person_fields`): only where the record is still
    `run`'s measure, unheld and not ended. Returns the record as written, or None."""
    with store.locked():
        cur = store.audit(owner, key)
        if not stage_audit.same_measure(cur, run) or not cur or cur.get("holder") or cur.get("ended"):
            return None
        person = stage_audit.person_fields(cur, reason, stage_audit._stamp(now()))
        out = stage_audit.finished(cur, "other", reason, now(), person=person)
        out["measure"] = "ended"
        store.put_audit(owner, key, out, again=True)
    return out


def coverage_reading(  # noqa: C901 — TD-3724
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
        listed = cov.waived_listed(body or "")
        if listed is None:
            return "the filing pull request's body lists the waivers under `Waived:`, for its fact-check", []
        if missing := [w for w in said if w.split(" — ")[0] not in listed]:
            return f"the filing pull request's body does not list the waiver {missing[0]} under `Waived:`", []
    return None, said


def audit_in(doc: Mapping[str, Any] | None, key: str) -> Mapping[str, Any] | None:
    """The audit of the flow `doc` whose key is `key`, or None."""
    for a in (doc or {}).get("audits") or []:
        if isinstance(a, Mapping) and flow3.key_of(a.get("name")) == key:
            return a
    return None


def _named_by(store: Any, number: int) -> str | None:
    """The open stage or job record that names pull request `number`, as `<its key>`, or None."""
    for kind, records in (("entry", store.entries), ("job", store.jobs)):
        for key, r in records().items():
            if isinstance(r, Mapping) and not r.get("closed_at") and str(r.get("pr")) == str(number):
                return f"{kind} {key}"
    return None


def fix_refusal(pr: PullRequest | None, number: int, branch: str, head: str | None, paths: list[str]) -> str | None:
    """Why the fix pull request `number` cannot be handed on, or None (§4.9c *An audit may fix the docs itself*): it is
    open on this repo, its head branch the run's fix branch `branch`, the worktree's `head` its head, every file it
    changes one `paths` takes, and its precheck green at its head. Whether a record names it is the caller's."""
    if pr is None:
        return f"pull request #{number} could not be read on the forge: try again"
    if pr.fork or pr.state != "OPEN":
        return f"pull request #{number} is not open on this repo"
    if why := not_ours(pr):
        return why
    if pr.branch != branch:
        return f"pull request #{number} is from `{pr.branch}`, not from this run's fix branch `{branch}`"
    if head != pr.head:
        return f"this worktree's head is not pull request #{number}'s head: push your work"
    for f in pr.files:
        if not audit_globs.matches(f, paths):
            return (
                f"pull request #{number} changes `{f}`, which no glob of the audit's `fixes:` paths takes: take it out "
                "(filing its finding as an entry) or close the pull request, and end again"
            )
    if not pr.precheck:
        return f"pull request #{number}'s precheck is not green at its head"
    return None


def fix_job(number: int, team: str, key: str, fixes: Mapping[str, Any], branch: str, at: str) -> dict[str, Any]:
    """The job record of an audit's fix pull request (§4.9d *An audit's fix pull request is a job too*): `pr-<n>`,
    `kind: fix`, the seat for pull requests nobody holds, the run's lease as `audit` and `fixes:`' `paths`, the audit's
    team, standing in the review stage `fixes:` names with no holder. `opened_at` keeps when the job began, which
    `entered_at` does not past its first move: a rework's end counts the ids handed to the job's session since then."""
    record = stage_job.new_job("unheld-pull-requests", number, team, at, kind="fix")
    return {
        **record,
        "audit": stage_audit.lease_ref(team, key),
        "paths": list(fixes["paths"]),
        "stage": flow3.key_of(fixes["to"]),
        "branch": branch,
        "pr": number,
        "opened_at": at,
    }


def end_audit(  # noqa: C901 — TD-3724
    store: StageStore,
    ref: str,
    caller: str,
    outcome: str,
    reason: str,
    *,
    team: str | None,
    given: Callable[[], Iterable[Mapping[str, Any]]],
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    leased: bool = False,
    filing: int | None = None,
    cap: Callable[[str, str], flow3.Batch | None] = lambda _team, _key: None,
    check_filing: (
        Callable[[Sequence[str], int, Mapping[str, Any], flow3.Batch, Collection[str]], tuple[str | None, str]] | None
    ) = None,
    listed: Callable[[str, str], int | None] = lambda _team, _key: None,
    check_list: Callable[[Sequence[str], int, int], tuple[str | None, str]] | None = None,
    waive: str | None = None,
    coverage_of: Callable[[str, str], tuple[bool, int]] = lambda _team, _key: (False, 0),
    read_findings: Callable[[Sequence[str], int | None, str | None], Any] | None = None,
    fix_pr: int | None = None,
    doc: Mapping[str, Any] | None = None,
    facts: Any = None,
    repo: str = "",
) -> dict[str, Any]:
    """Check an audit session's `outcome` and write the run's end: `{entry, outcome, went, repeat}`, `entry` the run's
    lease, or `Refused` with nothing written. `team` is the calling session's; `given()` the home's handed-out ids of
    the repo (`ids.json`'s `given`).

    `filing` is `--filing <n>`; `cap(team, key)` the audit's `batch:` limit (None: no `batch:`); `check_filing(named,
    n, run, cap, mine)` (`mine` the named ids handed out in the run)
    reads the filing pull request and returns `(why it is refused or None, the head it read)`
    (`stage_audit_filing.refusal`, TD-3038). `listed(team, key)` is the audit's `list:` (None: none) and
    `check_list(named, n, cap)` its check, as `check_filing`'s (`stage_audit_filing.list_refusal`, TD-3645); an accepted
    end of such an audit that reads its range is kept in the record's `ends`.

    `waive` is the text of `--waive <file>`; `coverage_of(team, key)` whether the audit has `coverage:` and its
    `waive-max`; `read_findings(named, filing, filing_head)` the findings the coverage check reads
    (`coverage_reading`).

    `doc` is the team's flow, whose audit's `fixes:` turns on the fix pull request, `fix_pr` the session's
    `--fix-pr`, and `facts` the forge's and the worktree's reader (`stage_end.ForgeFacts`, TD-3039). Under `batch:` a
    fix pull request with no entry named is a whole end: a run whose every finding is wording names no filing pull
    request."""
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
        filed = named(said, repo) if outcome == "findings-filed" else []
        batch, one = cap(owner, key), listed(owner, key)
        if refused := filing_refusal(outcome, filed, filing, batch, one):
            raise Refused(refused)
        if refused := stage_audit.end_refusal(outcome, said, filed, fix_pr):
            raise Refused(refused)
        fixes = stage_audit.fixes_of(audit_in(doc, key))
        branch = stage_audit.fix_branch(owner, key, run.get("started_at")) if fixes else None
        if fix_pr is not None and (fixes is None or branch is None):
            raise Refused(f"the audit {key} has no `fixes:` in its flow, so it hands on no fix pull request")
        open_fix = _open_fix(facts, branch) if branch and fix_pr is None else None
        if open_fix is not None and outcome != "other":
            raise Refused(
                f"pull request #{open_fix.number} is open from this run's fix branch `{branch}`: name it with "
                "`findings-filed --fix-pr "
                f"{open_fix.number}`, or close it, and end again"
            )
        pr = None
        if fix_pr is not None:
            pr = facts.pull_request(None, fix_pr) if facts is not None else None
            at = facts.worktree_head() if facts is not None else None
            if refused := fix_refusal(pr, fix_pr, str(branch), at, fixes["paths"]):
                raise Refused(refused)
            if holder := _named_by(store, fix_pr):
                raise Refused(f"pull request #{fix_pr} is named by the open record of {holder}: it is not this run's")
        mine: set[str] = set()
        if filed:
            mine = filed_in_run(given(), caller, run.get("started_at"))
            # under `batch:` an id not handed out may be an open entry the filing pull request added findings to,
            # which its check reads (§4.9c *A later run adds to an open entry in place of filing another*)
            adds = batch is not None and filing is not None
            if (stray := [t for t in filed if t not in mine]) and not adds:
                raise Refused(
                    f"{', '.join(stray)} {'was' if len(stray) == 1 else 'were'} not filed in this run: name only the "
                    "entries whose ids `ao td reserve` gave you since the run started"
                )
        head = None
        if filing is not None and (batch is not None or one is not None):
            if one is not None:
                if check_list is None:
                    raise Refused("the filing pull request could not be read: try again")
                why, head = check_list(filed, filing, one)
            elif check_filing is None:
                raise Refused("the filing pull request could not be read: try again")
            else:
                why, head = check_filing(filed, filing, run, batch, mine & set(filed))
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
        if open_fix is not None:  # `other` with a fix pull request open: the home closes it (§4.9c),
            # before the run's end is written, so a retry after a failed close counts no second stop
            why = (
                f"The audit {key} of team {owner} ended its run `other` ({said}) without handing this pull request "
                "on, so the home closes it: the audit's next run reads the same range again."
            )
            try:
                facts.close_pull_request(open_fix.number, why, open_fix.branch)
            except Exception as e:  # noqa: BLE001 — nothing is written, and the session tries again
                raise Refused(f"pull request #{open_fix.number} could not be closed ({e}): try again") from None
        person = None
        if outcome == "other":
            person = stage_audit.person_fields(run, said, stage_audit._stamp(now()))
        ended = stage_audit.finished(
            run,
            outcome,
            said,
            now(),
            by=caller,
            filing=filing if head else None,
            filing_head=head,
            person=person,
            waived=waived,
            fix_pr=fix_pr,
            listed=one is not None,
            entry=filed[0] if one is not None and filed else None,
        )
        if pr is not None and fixes is not None:
            job = fix_job(fix_pr, owner, key, fixes, str(branch), ended["ended"]["at"])
            store.put_fix(owner, key, ended, job, f"audit {owner}/{key} hands on #{fix_pr}", again=True)
        else:
            store.put_audit(owner, key, ended, again=True)
    return {"entry": ref, "outcome": outcome, "went": PERSON if outcome == "other" else DONE, "repeat": False}
