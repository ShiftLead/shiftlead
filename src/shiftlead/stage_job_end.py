"""`ao stage end` from a built-in seat's job session (design §4.9d *How each one runs*, §4.7, TD-2053).

A job's session holds its work order's reference (`board:<8 hex>`, `pr:<n>`), not an entry, and ends its job with
`work-pushed` or `other`, and a pull request's job also with `closed-unmerged` (TD-2165): a reason given and the pull
request the job was given read on the forge as closed and not merged, it closes the record as Reconcile closes one whose
object is gone; from the session the record last named, after Reconcile closed it, it is answered as a repeat, *the
job is closed*. `work-pushed` is checked as a build stage's is — the branch pushed, its pull request open on
this repo at the worktree's head, its precheck green — except that no entry need be archived; and, for a board answer,
that the pull request closes the decided line (it moves the line's file into the board's archive); for a moved
repo's answered entry, what `_check_answer` reads; for a pull request nobody holds, that it is the one the job was
given. Accepted, the record stands in its team's flow as a
record of the stage that takes `other` entries would: it takes that stage's `work-pushed` destination, counted against
the flow's limits and its cap on moves as an entry's move is. A job goes only to that stage, to a review stage and to
`merge`; any other destination, a limit or the cap reached, and `other` send the job to the person: the record keeps why
and waits, its notice drawn from it and nothing written in a repo (§4.4b).

A record the flow sent to one of its review stages is ended by that stage's session, which holds the same reference:
its outcomes are the review stage's (`ship`, `changes-wanted`, `other`), checked as an entry's verdict is (`ship` on
the head the session read being the pull request's head now) and posted as the `cadence-review:` comment the gate's
review row reads; its rows carry no `run` and no `findings` (§4.9c *What a run records*). Its move goes where the
review stage sends that outcome, by the same rule: back to the job's stage (a fresh job session, told the review's
reason), to another review stage or to `merge`, counted as any move; anything else goes to the person.

**An audit's fix pull request** (`kind: fix`, §4.9c *An audit may fix the docs itself*, TD-3039) is a job but for two
moves, which replace the stages' own destinations (`fix_target`): a `changes-wanted` at any review stage goes to the
job's own stage, where the seat's job session reworks it, and its `work-pushed` there goes back to the review stage its
audit's `fixes:` names (`fix_to`); each counted against that outcome's limit at the stage it leaves. The rework's
`work-pushed` is refused for a file the record's `paths` do not take, unless it is an entry's file the pull request
adds to the ledger under an id the home handed the job's session since the job began (`fix_files`).

`stage_end.call` routes a job's reference here. A job sent to `merge` is merged by the home (`stage_job_merge`).
The tick offers a review stage's session on a job (`stage_job.choose`, `stage_job_start.review_launch`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from sessionorc import entryid, ledgerboard, reports, workorders
from shiftlead import audit_globs, flow3, stage_audit, stage_job
from shiftlead.stage_end import (
    CLOSED_UNMERGED,
    NEEDS_NO_REASON,
    NOT_RECORDED,
    PR_JOB_ALONE,
    PullRequest,
    Refused,
    _check_read,
    _review_body,
    destination,
    not_ours,
    unheld,
)
from shiftlead.stage_job_start import job_stage, lane_of
from shiftlead.stagerecord import StageStore, _now

OUTCOMES = ("work-pushed", flow3.OTHER)
PR_OUTCOMES = ("work-pushed", CLOSED_UNMERGED, flow3.OTHER)  # a pull request's job's (§4.9d)
CLOSED = "closed"  # where `closed-unmerged` takes a job: its record closed
REVIEW_OUTCOMES = (*flow3.OUTCOMES["review"], flow3.OTHER)
BOARD_DIR = "docs/user_attention"
REF = re.compile(rf"(?:{re.escape(workorders.PREFIX)}[0-9a-f]{{8}}|{re.escape(workorders.PR_PREFIX)}[1-9]\d{{0,6}})")


def is_ref(ref: str) -> bool:
    """Whether `ref` is a job's work order reference, the one a job's session holds."""
    return bool(REF.fullmatch(ref or ""))


def answer_ref(store: StageStore, ref: str, caller: str, leased: bool = False) -> bool:
    """Whether `caller`'s reference `TD-n` is a moved repo's answer job's, not an entry's stage (§4.4b): the record
    `answer-TD-n` names it as holder, took its last move or closed with it — or, `leased`, stands open with no holder,
    which is an offer not yet recorded — and no entry record of `TD-n` names it. A job's session is named for its job
    (`stage_job_start.name_of`, `review_name`), so no other caller's end reads the job's record."""
    if not stage_job.is_answer(ref) or "-job-" not in caller:
        return False
    record = store.job(stage_job.key_of("board-answers", ref))
    if record is None:
        return False
    last = (record.get("history") or [{}])[-1]
    if record.get("holder") == caller or last.get("by") == caller or record.get("closed_holder") == caller:
        return True
    return leased and unheld(record) and (store.entry(ref) or {}).get("holder") != caller


def key_of_ref(ref: str) -> str:
    """The job's key from its session's reference: `board:1a2b3c4d` → `board-1a2b3c4d`, `TD-n` → `answer-TD-n`,
    `pr:12` → `pr-12`."""
    if stage_job.is_answer(ref):
        return stage_job.key_of("board-answers", ref)
    if not is_ref(ref):
        raise Refused(f"{ref} is no job's reference")
    if ref.startswith(workorders.PREFIX):
        return stage_job.key_of("board-answers", ref[len(workorders.PREFIX) :])
    return stage_job.key_of("unheld-pull-requests", ref[len(workorders.PR_PREFIX) :])


def closes_line(files: tuple[str, ...], item: str, board: str = BOARD_DIR) -> bool:
    """Whether a pull request's files close the board item `item` (its eight hex digits): its file, named
    `<date>-<id>.md`, lands under `archive/` of the board's directory `board` (a v3 board's, its stub's name less
    `.md`)."""
    under = PurePosixPath(board.rstrip("/")) / "archive"
    for f in files:
        p = PurePosixPath(f)
        if p.name.endswith(f"-{item}.md") and p.is_relative_to(under):
            return True
    return False


def board_dir(root: str | Path) -> str:
    """The board's directory in the repo at `root`, as `closes_line` reads it (`workorders.board_rel`)."""
    rel = PurePosixPath(workorders.board_rel(root).as_posix())
    return str(rel.with_suffix("") if rel.suffix == ".md" else rel)


def _stage(doc: Mapping[str, Any], key: str | None) -> dict[str, Any] | None:
    for st in doc.get("stages") or []:
        if isinstance(st, Mapping) and flow3.key_of(st.get("name")) == key:
            return dict(st)
    return None


def _gates(text: str) -> list[str]:
    """The person's gates an entry's `Blocked by` holds, as `ledgerboard` writes them."""
    read = ledgerboard.entries(text)
    if not read:
        return []
    g = ledgerboard.parse_gates(read[0]["blocked_raw"], moved=True)
    return [f"{kind} ({who})" for kind in ("decision", "step") for who in g[f"{kind}s"]]


def _check_answer(pr: PullRequest, facts: Any, tid: str, ledger_dir: str) -> None:
    """A moved repo's answer job's `work-pushed` beyond a build stage's facts (§4.4b): at the pull request's head the
    entry is archived, or no gate of the person's on it holds an answer — it is gone, or asked again — and each part
    the base's `Covers:` named that keeps a `decision` of the person's is still named by the entry that carries it."""
    base_dir = ledger_dir.strip("/")
    name = _file_name(pr, facts, base_dir, tid)
    path, gone = f"{base_dir}/{name}.md", f"{base_dir}/archive/{name}.md"
    if path not in pr.files and gone not in pr.files:
        raise Refused(f"pull request #{pr.number} does not change {tid}: take what was answered off it, or ask again")
    head, base = facts.text_at(path, pr.head), facts.text_at(path, pr.base)
    if head is None and facts.text_at(gone, pr.head) is None:
        raise Refused(f"pull request #{pr.number} holds no {path} and no {gone}: the entry is archived, never removed")
    if head is not None:
        readme = facts.text_at(f"{base_dir}/README.md", pr.head) or ""
        not_answers = ledgerboard.ledger_not_answers(readme)
        for gate in _gates(head):
            if ledgerboard.answer_standing(head, gate, not_answers) is not None:
                raise Refused(
                    f"{tid} still holds the answered gate {gate} at pull request #{pr.number}'s head: take it off "
                    "(`ledger.py applied`), ask again (`ledger.py ask` or `step`), or archive the entry"
                )
    _check_covers(pr, facts, tid, base_dir, head, base)


def _file_name(pr: PullRequest, facts: Any, ledger_dir: str, tid: str) -> str:
    """What the entry's file is named: its id as written, else padded to the ledger's width, as `stage_fetch.entry_on`
    looks for it (`TD-42`'s file may be `TD-042.md`): the first the base holds or the pull request changes."""
    for name in dict.fromkeys((tid, entryid.norm(tid))):
        path = f"{ledger_dir}/{name}.md"
        if path in pr.files or facts.text_at(path, pr.base) is not None:
            return name
    return tid


def _check_covers(pr: PullRequest, facts: Any, tid: str, ledger_dir: str, head: str | None, base: str | None) -> None:
    """A part the entry covered at the base, open at the head with that decision, is covered at the head, or was let
    go and asked a question of its own (§4.4b), or is refused: nothing may be left holding a gate that no question
    asks."""
    if base is None or not (record := ledgerboard.entries(base)):
        return
    for person in ledgerboard.parse_gates(record[0]["blocked_raw"], moved=True)["decisions"]:
        gate = f"decision ({person})"
        for part in ledgerboard._gate_written(base, record[0], "decision")["covers"]:
            text = facts.text_at(f"{ledger_dir}/{_file_name(pr, facts, ledger_dir, part)}.md", pr.head)
            if ledgerboard._carried(text, gate, moved=True) is None:
                continue
            above = ledgerboard.entries(head)[0] if head is not None and ledgerboard.entries(head) else None
            if above is not None and ledgerboard._covered(part, person, above, {above["id"]: head}):
                continue
            was = facts.text_at(f"{ledger_dir}/{_file_name(pr, facts, ledger_dir, part)}.md", pr.base)
            if _asked_anew(was, text, gate):
                continue
            raise Refused(
                f"{part} is left with {gate} at pull request #{pr.number}'s head and nothing covers it: "
                f"`ledger.py applied {tid}` takes it off, or ask again with it in `Covers`"
            )


def _asked_anew(base: str | None, head: str, gate: str) -> bool:
    """Whether the part's `gate` was let go and then written anew with a question of its own: the Log lines the pull
    request adds hold a `gate applied` and after it a `gate added`, and the entry has its `**Ask:**`."""
    old = Counter((x["date"], x["text"]) for x in ledgerboard.log_lines(base or ""))
    let_go = False
    for line in ledgerboard.log_lines(head):
        if old[(line["date"], line["text"])]:
            old[(line["date"], line["text"])] -= 1
        elif line["kind"] == "gate-applied" and line["gate"].lower() == gate.lower():
            let_go = True
        elif line["kind"] == "gate-added" and line["gate"].lower() == gate.lower() and let_go:
            return ledgerboard._gate_written(head, ledgerboard.entries(head)[0], "decision")["sentence"] is not None
    return False


def _check_pushed(  # noqa: C901 — TD-3724
    record: Mapping[str, Any],
    facts: Any,
    board: str,
    filing: Iterable[str] = (),
    ledger_dir: str = "docs/ledger",
) -> PullRequest:
    """`work-pushed`'s fact for a job: a build stage's, no entry's archive asked for, and the job's own pull request
    or, for an answered entry, `_check_answer`'s."""
    seat, obj = str(record.get("seat")), str(record.get("object"))
    carry = record.get("kind") == stage_job.CARRY  # a pull request of its own: its object is closed
    given = int(obj) if seat == "unheld-pull-requests" and not carry else None
    branch = record.get("branch") or facts.branch()
    if not branch and given is None:
        raise Refused("this worktree is on no branch: work on the job's branch and push it")
    pr = facts.pull_request(branch, record.get("pr") or given)
    if pr is None:
        raise Refused(f"the branch {branch} has no open pull request of this repo: open it, then end the job")
    if pr.fork or pr.state != "OPEN":
        raise Refused(f"pull request #{pr.number} is not open on this repo")
    if why := not_ours(pr):
        raise Refused(why)
    if given is not None and pr.number != given:
        raise Refused(f"pull request #{pr.number} is not #{given}, the one this job was given")
    if facts.worktree_head() != pr.head:
        raise Refused(f"this worktree's head is not pull request #{pr.number}'s head: push your work")
    if not pr.precheck:
        raise Refused(f"pull request #{pr.number}'s precheck is not green at its head")
    if seat == "board-answers" and stage_job.is_answer(obj):
        _check_answer(pr, facts, obj, ledger_dir)
    elif seat == "board-answers" and not closes_line(pr.files, obj, board):
        raise Refused(f"pull request #{pr.number} does not close the board line {obj}: close it on the branch")
    if carry:  # none of the dropped code can merge by this road; a renamed file's old name counts
        paths = list(filing)
        if code := next((f for f in facts.files_of(pr.number) if not reports.filing([f], paths)), None):
            raise Refused(
                f"pull request #{pr.number} changes `{code}`, which is no file of the ledger or the board: a carry "
                "job's pull request holds those alone, so take it out, and end again"
            )
    return pr


def fix_to(doc: Mapping[str, Any], record: Mapping[str, Any]) -> str | None:
    """The review stage a fix job's `work-pushed` goes back to: its audit's `fixes:` `to` in the team's flow, by key;
    None where the audit or its `fixes:` is gone from the flow."""
    lease = str(record.get("audit") or "")
    team, _, key = lease.removeprefix(stage_audit.LEASE_PREFIX).partition("/")
    for a in doc.get("audits") or []:
        if isinstance(a, Mapping) and flow3.key_of(a.get("name")) == key and team:
            fixes = stage_audit.fixes_of(a)
            return flow3.key_of(fixes["to"]) if fixes else None
    return None


def fix_target(record: Mapping[str, Any], doc: Mapping[str, Any], here: str, at: str, outcome: str) -> str | None:
    """Where a fix job's move goes in place of the stage's own destination (§4.9c): `changes-wanted` at a review stage
    to the job's own stage `here`, `work-pushed` at `here` to `fix_to`; None for any other job and move (the stage's own
    destination stands), and for a `work-pushed` whose audit no longer gives `fixes:`."""
    if record.get("kind") != stage_job.FIX:
        return None
    if at != here and outcome == "changes-wanted":
        return here
    if at == here and outcome == "work-pushed":
        return fix_to(doc, record)
    return None


ENTRY_FILE = entryid.FILE_FROM_1


def job_began(record: Mapping[str, Any]) -> Any:
    """When a fix job began: its kept `opened_at`; for a record written before it was kept, its first move's time (the
    first review's, before any rework), else its `entered_at`."""
    first = (record.get("history") or [{}])[0]
    return record.get("opened_at") or first.get("at") or record.get("entered_at")


def fix_files(
    record: Mapping[str, Any],
    pr: PullRequest,
    facts: Any,
    caller: str,
    given: Callable[[], Iterable[Mapping[str, Any]]] | None,
    ledger_dir: str,
) -> None:
    """A fix job's rework's `work-pushed`, beyond a job's facts (§4.9c): every file the pull request changes is one the
    record's `paths` take, or an entry's file it adds to the ledger directory (not there at its base) whose id the home
    handed the job's session (`ao td reserve`) since the job began (`job_began`), so an entry an earlier rework filed
    in the pull request still counts at a later one. Raises `Refused` naming the first other."""
    from shiftlead.stage_audit_end import filed_in_run  # it imports this module's neighbours, not this one

    paths = [str(g) for g in record.get("paths") or []]
    entry = re.compile(re.escape(ledger_dir.strip("/")) + "/" + ENTRY_FILE)
    mine: set[str] | None = None
    for f in pr.files:
        if paths and audit_globs.matches(f, paths):
            continue
        if m := entry.fullmatch(f):
            if mine is None:
                mine = filed_in_run(given() if given is not None else (), caller, job_began(record))
            if m.group(1) in mine and facts.text_at(f, pr.base) is None:
                continue
        raise Refused(
            f"pull request #{pr.number} changes `{f}`, which no glob of the audit's `fixes:` paths takes and which is "
            "no new entry's file under an id `ao td reserve` gave you: take it out, and end again"
        )


def _where(doc: Mapping[str, Any], here: str, to: str) -> str:
    """Where a job's move lands: `merge`, a review stage or the job's own stage; anything else is the person's."""
    if to == "merge" or to == here:
        return to
    after = _stage(doc, to)
    return to if after is not None and after.get("does") == "review" else "person"


def _counted(record: dict[str, Any], doc: Mapping[str, Any], at: str, outcome: str, where: Mapping[str, Any]) -> str:
    """Count a move from `at` to a stage, as an entry's is: the reason it goes to the person instead, or `""`."""
    count, counts = f"{at}:{outcome}", record.setdefault("counts", {})
    limit, cap = where.get("limit"), doc.get("max-moves", flow3.MAX_MOVES)
    if limit is not None and int(counts.get(count, 0)) >= int(limit):
        return f"{outcome} from {at} reached its limit of {limit}"
    if int(record.get("moves") or 0) >= int(cap):
        return f"the job reached the flow's cap of {cap} moves"
    counts[count] = int(counts.get(count, 0)) + 1
    record["moves"] = int(record.get("moves") or 0) + 1
    return ""


def _route(
    record: dict[str, Any],
    doc: Mapping[str, Any],
    stage: Mapping[str, Any],
    here: str,
    at: str,
    outcome: str,
    said: str,
) -> tuple[str, str]:
    """Where `outcome` at stage `at` takes the job, its move counted, and why, for the notice when it is the
    person's."""
    where = destination(stage, outcome)
    target = fix_target(record, doc, here, at, outcome) or str(where["to"])  # a fix job's two moves (TD-3039)
    went, why = _where(doc, here, target), said
    if went == "person" and target != "person":
        why = f"the flow sends {outcome} from {at} to {target}, a stage a job never goes to"
    elif went == "person":
        why = f"the flow sends {outcome} from {at} to the person"
    elif went != "merge":  # a move to merge is no stage's, so never counted, as an entry's is not
        why = _counted(record, doc, at, outcome, where)
        went = "person" if why else went
    return went, why


def _write_move(
    store: StageStore,
    record: dict[str, Any],
    at: str,
    outcome: str,
    said: str,
    by: str,
    head: str | None,
    went: str,
    why: str,
) -> None:
    """Write the move from `at` on the record: its history row, no holder, and `merging`, the person or the stage."""
    step = {"from": at, "outcome": outcome, "reason": said, "by": by, "to": went, "head": head, "at": _now()}
    record["history"] = [*(record.get("history") or []), step]
    record["holder"] = None
    record["stage"] = at if went in ("person", "merge") else went
    record["entered_at"] = _now()
    record["offers"] = 0
    if went == "merge":
        record["waits"] = "merging"
        record["merging"] = {"head": head, "stage": at, "outcome": outcome}
        store.put_job(record, f"{outcome}: merging", again=True)
    elif went == "person":
        store.put_job(stage_job.to_person(record, why), f"{outcome}: to the person", again=True)
    else:
        store.put_job(record, f"{outcome}: to {went}", again=True)


def pass_review(
    store: StageStore,
    record: dict[str, Any],
    doc: Mapping[str, Any],
    head: str | None,
) -> None:
    """Pass the `only-when` review stage the job stands at, with no session (§4.9c *A review that runs only
    sometimes*): `{head, passed}` written and the stage's `ship` move taken, no review posted. `Refused` with nothing
    written where the stage is not one, or `head` was not read."""
    here, at = job_stage(doc), str(record.get("stage"))
    stage = _stage(doc, at)
    if here is None or stage is None or not stage.get("only-when"):
        raise Refused(f"{at} is not an only-when stage of the flow")
    if not head:
        raise Refused("the pull request's head was not read")
    record.setdefault("verdicts", {})[at] = {"head": head, "passed": True}
    went, why = _route(record, doc, stage, here, at, "ship", "passed: nothing for this stage to read")
    _write_move(store, record, at, "ship", "passed: nothing for this stage to read", "home", head, went, why)


def _close_unmerged(
    store: StageStore, record: dict[str, Any], ref: str, caller: str, at: str, said: str, facts: Any
) -> dict[str, Any]:
    """`closed-unmerged`'s fact, read on the forge: the pull request the job was given is closed and not merged, and
    for a `carry` job each it was given and its own, where it has one. The record then
    closes as Reconcile closes one whose object is gone (`stage_job.closed`), its move in the history."""
    own = record.get("pr")
    if record.get("kind") == stage_job.CARRY:
        numbers = [int(x["pr"]) for x in record.get("carries") or []] + ([int(own)] if own else [])
        # one it opened and never ended with is on no record: the branch it was told to name, or the worktree's, has it
        for branch in () if own else (f"carry-pr-{record.get('object')}", facts.branch()):
            if branch and (found := facts.pull_state(branch, None)) is not None:
                numbers.append(found.number)
    else:
        numbers = [int(own or str(record.get("object")))]
    for number in numbers:
        pr = facts.pull_state(None, number)
        if pr is None:
            raise Refused(f"pull request #{number} could not be read on the forge: try again")
        if pr.state != "CLOSED":
            state = "merged" if pr.state == "MERGED" else "still open" if pr.state == "OPEN" else pr.state.lower()
            raise Refused(
                f"pull request #{number} is {state}: {CLOSED_UNMERGED} ends a job whose pull request was closed"
            )
    step = {"from": at, "outcome": CLOSED_UNMERGED, "reason": said, "by": caller, "to": CLOSED, "head": pr.head}
    record["history"] = [*(record.get("history") or []), {**step, "at": _now()}]
    store.put_job(stage_job.closed(record), f"{CLOSED_UNMERGED}: closed", again=True)
    return {"entry": ref, "outcome": CLOSED_UNMERGED, "went": CLOSED, "repeat": False}


def end_job(  # noqa: C901 — TD-3724
    store: StageStore,
    ref: str,
    caller: str,
    outcome: str,
    reason: str,
    doc: Mapping[str, Any],
    facts: Any,
    *,
    board: str = BOARD_DIR,
    review_counts: tuple[int, int] | None = None,
    leased: bool = False,
    given: Callable[[], Iterable[Mapping[str, Any]]] | None = None,
    ledger_dir: str = "docs/ledger",
    filing: Iterable[str] = (),
    begun: Callable[[int], str | None] = lambda _number: None,
) -> dict[str, Any]:
    """Check a job session's `outcome` and write its move: `{entry, outcome, went, repeat}`, `entry` the job's
    reference, or `Refused` with nothing written. `board` is the board's
    directory (`board_dir`).
    `review_counts` is a review stage's `(n, m)` (`stage_end.counts`): `n` is posted on its comment, and no row of a
    job's record carries it. `leased`: the caller holds the job's live lease, so an end on a record absent, or open with
    no holder and waiting on nothing, is refused with *run it again* (§4.9c act 5, `stage_end.end`). `given()` is the
    home's handed-out ids of the repo and `ledger_dir` its ledger's directory, for a fix job's rework (`fix_files`).
    `filing` are the ledger's and the board's paths (`workorders.filing_paths`), a `carry` job's `work-pushed`'s.
    `begun(number)` is why an audit's filing pull request is not to be ended with `work-pushed`: an entry it lengthens
    can no longer be added to (§4.9c *A later run adds to an open entry in place of filing another*, TD-4408)."""
    key = key_of_ref(ref)
    if outcome == CLOSED_UNMERGED and not ref.startswith(workorders.PR_PREFIX):
        raise Refused(PR_JOB_ALONE)
    said = " ".join((reason or "").split())
    with store.locked():
        found = store.job(key)
        if found is None:
            raise Refused(NOT_RECORDED if leased else f"{ref} has no job record")
        record = dict(found)
        last = (record.get("history") or [None])[-1]
        if record.get("holder") != caller or record.get("closed_at"):
            if last and last.get("by") == caller and last.get("outcome") == outcome:
                return {"entry": ref, "outcome": outcome, "went": last.get("to"), "repeat": True}
            if outcome == CLOSED_UNMERGED and record.get("closed_at") and record.get("closed_holder") == caller:
                return {"entry": ref, "outcome": outcome, "went": CLOSED, "repeat": True, "said": "the job is closed"}
            if leased and unheld(record):
                raise Refused(NOT_RECORDED)
            raise Refused("the job is closed" if record.get("closed_at") else "this job is not yours")
        here = job_stage(doc)
        stage = _stage(doc, here)
        if here is None or stage is None:
            raise Refused("the team's flow has no stage that takes other entries, so a job has no place in it")
        at = here if record.get("stage") in (None, here) else str(record.get("stage"))
        if at != here:  # a review stage's session on the job's pull request
            stage = _stage(doc, at)
            if stage is None or stage.get("does") != "review":
                raise Refused(f"{ref} stands at stage {at}, which is no review stage of the team's flow")
            if outcome not in REVIEW_OUTCOMES:
                listed = ", ".join(REVIEW_OUTCOMES)
                raise Refused(f"{outcome} is not an outcome of a review stage: its outcomes are {listed}")
        elif outcome not in (taken := PR_OUTCOMES if ref.startswith(workorders.PR_PREFIX) else OUTCOMES):
            raise Refused(f"{outcome} is not an outcome of a job: its outcomes are {', '.join(taken)}")
        if outcome not in NEEDS_NO_REASON and not said:
            raise Refused(f"{outcome} needs --reason")
        if outcome == CLOSED_UNMERGED:
            return _close_unmerged(store, record, ref, caller, at, said, facts)
        head: str | None = None
        went, why = "person", said
        if outcome == "work-pushed":
            pr = _check_pushed(record, facts, board, filing, ledger_dir)
            if record.get("seat") == "unheld-pull-requests" and (taken_up := begun(pr.number)):
                raise Refused(taken_up)
            if record.get("kind") == stage_job.FIX:
                fix_files(record, pr, facts, caller, given, ledger_dir)
            record["branch"], record["pr"], head = pr.branch, pr.number, pr.head
        elif outcome in ("ship", "changes-wanted"):
            pr, head = _check_read(record, facts, ship=outcome == "ship")
            verdict = "SHIP" if outcome == "ship" else "BLOCK"
            n = (review_counts or (0, 0))[0]
            facts.post_review(pr.number, _review_body(stage, caller, verdict, head, pr.files, said, n))
            record.setdefault("verdicts", {})[at] = {"head": head, "stage": at, "outcome": outcome}
        if outcome != flow3.OTHER:
            went, why = _route(record, doc, stage, here, at, outcome, said)
        _write_move(store, record, at, outcome, said, caller, head, went, why)
    return {"entry": lane_of(record), "outcome": outcome, "went": went, "repeat": False}
