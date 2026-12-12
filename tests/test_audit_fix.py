"""An audit may fix the docs itself, in one pull request a review stage reads (design §4.9c *An audit may fix the docs
itself*, *What the review stage reads*, *Pull requests nobody holds*; §4.9d *An audit's fix pull request is a job too*;
TD-3039).

The flow is `design-wise`'s shape with its docs audit given `fixes: {paths: [docs/**], to: Fact-check}`: *Fact-check*'s
`changes-wanted` and refused merge point at *Design*, a stage no job enters, so a fix job goes to *Build* instead."""

from __future__ import annotations

import contextlib
import copy
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from shiftlead import (
    flow3,
    stage_audit,
    stage_audit_end,
    stage_audit_pass,
    stage_job,
    stage_job_end,
    stage_job_merge,
    stage_job_pass,
    stage_job_tick,
)
from shiftlead.stage_end import PullRequest, Refused
from shiftlead.stage_job_make import JobReach

pytestmark = pytest.mark.unit

ME = "ao-repo-audit-core-docs-audit"
REF = "audit:core/docs-audit"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
START = "2026-12-09T10:00:00Z"
BRANCH = "audit-fix/core/docs-audit/20261209T100000Z"
HEAD = "b" * 40
READ_FROM = "f" * 40


def wise(to: str = "Fact-check") -> dict:
    doc = yaml.safe_load((flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text(encoding="utf-8"))
    doc["audits"][0]["fixes"] = {"paths": ["docs/**", "!docs/ledger/**"], "to": to}
    return doc


# -- the flow's check (rule 10) --------------------------------------------------------------------------------------


def test_fixes_naming_a_review_stage_that_reads_every_pull_request_passes_the_check():
    got = flow3.check(wise(), place="package")
    assert got.usable, got.problems


@pytest.mark.parametrize(
    "fixes, words",
    [
        ({"paths": ["docs/**"], "to": "Protected read"}, "reads only some pull requests"),
        ({"paths": ["docs/**"], "to": "Build"}, "names a review stage of this flow"),
        ({"paths": ["docs/**"], "to": "Nowhere"}, "names a review stage of this flow"),
        ({"paths": [], "to": "Fact-check"}, "`paths` is a list of globs"),
        ({"paths": ["docs/**"], "to": "Fact-check", "limit": 3}, "unknown key `limit` in `fixes:`"),
        (["docs/**"], "is written `{paths"),
    ],
)
def test_fixes_is_refused_where_its_to_or_its_paths_are_not_rule_10s(fixes, words):
    doc = wise()
    doc["audits"][0]["fixes"] = fixes
    got = flow3.check(doc, place="package")
    assert not got.usable and any(words in p and "Docs audit" in p for p in got.problems), got.problems


def test_the_built_in_audits_carry_no_fixes():
    doc = yaml.safe_load((flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text(encoding="utf-8"))
    assert all("fixes" not in a for a in doc["audits"])


# -- the run's fix branch --------------------------------------------------------------------------------------------


def test_the_fix_branch_is_named_by_the_team_the_audit_and_the_runs_start():
    assert stage_audit.fix_branch("core", "docs-audit", START) == BRANCH
    assert stage_audit.fix_branch("core", "docs-audit", "not a time") is None


def test_two_runs_at_the_same_base_on_a_quiet_repo_each_have_a_branch_of_their_own():
    first = stage_audit.started("s-1", "c0ffee", NOW)
    second = stage_audit.started("s-2", "c0ffee", NOW + timedelta(hours=6))  # an hours clock, no merge between
    assert first["base"] == second["base"]
    a = stage_audit.fix_branch("core", "docs-audit", first["started_at"])
    b = stage_audit.fix_branch("core", "docs-audit", second["started_at"])
    assert a and b and a != b


# -- the run's end ---------------------------------------------------------------------------------------------------


def run(**over) -> dict:
    return {
        "started_at": START,
        "holder": ME,
        "base": "a" * 40,
        "offers": 1,
        "ended": None,
        "read_from": READ_FROM,
        **over,
    }


class Store:
    def __init__(self, record, *, entries=None, jobs=None):
        self.record = record
        self.entries_ = dict(entries or {})
        self.jobs_ = dict(jobs or {})
        self.writes: list[str] = []

    def locked(self):
        return threading.RLock()

    def audit(self, team, key):
        return copy.deepcopy(self.record)

    def put_audit(self, team, key, record):
        self.record = copy.deepcopy(dict(record))
        self.writes.append("audit")

    def put_fix(self, team, key, record, job, why):
        self.record = copy.deepcopy(dict(record))
        self.jobs_[job["id"]] = copy.deepcopy(dict(job))
        self.writes.append("fix")

    def entries(self):
        return copy.deepcopy(self.entries_)

    def jobs(self):
        return copy.deepcopy(self.jobs_)


def fix_pr(**kw) -> PullRequest:
    base = {
        "number": 77,
        "head": HEAD,
        "branch": BRANCH,
        "state": "OPEN",
        "fork": False,
        "precheck": True,
        "files": ("docs/design/4.9c-flows.md", "docs/glossary.md"),
    }
    return PullRequest(**{**base, **kw})


@dataclass
class Forge:
    """The forge and the worktree as an audit's end reads them: the pull request by number, the one open from a branch,
    and the closes it was asked to make."""

    pr: PullRequest | None = None
    on_branch: dict[str, PullRequest] = field(default_factory=dict)
    local: str = HEAD
    closed: list[tuple[int, str]] = field(default_factory=list)

    def worktree_head(self):
        return self.local

    def pull_request(self, branch, number):
        if number is not None:
            return self.pr if self.pr is not None and self.pr.number == number else None
        return self.on_branch.get(branch)

    def close_pull_request(self, number, comment, branch):
        self.closed.append((number, comment))


def given(*ids, by=ME, at="2026-12-09T10:30:00Z"):
    return [{"id": i, "by": by, "at": at} for i in ids]


def end(
    store,
    outcome,
    reason="",
    *,
    fix=None,
    forge=None,
    doc=None,
    ids=(),
    batch=None,
    filing=None,
    filed=None,
    lines=None,
):
    """`batch` is the audit's `batch:` cap as the home reads it (TD-3038), `filed` what its filing check answers,
    `lines` the home's board lines written."""

    def line(text):
        if lines is not None:
            lines.append(text)
        return "1a2b3c4d"

    return stage_audit_end.end_audit(
        store,
        REF,
        ME,
        outcome,
        reason,
        team="core",
        given=lambda: list(ids),
        line=line,
        now=lambda: NOW,
        fix_pr=fix,
        doc=wise() if doc is None else doc,
        facts=forge if forge is not None else Forge(fix_pr()),
        filing=filing,
        cap=lambda _team, _key: batch,
        check_filing=(lambda named, n, run, cap: filed) if filed is not None else None,
    )


def test_an_audit_with_fixes_ends_findings_filed_naming_its_fix_pull_request_and_no_entry():
    store = Store(run())
    got = end(store, "findings-filed", "", fix=77)
    assert got == {"entry": REF, "outcome": "findings-filed", "went": "done", "repeat": False}
    assert store.writes == ["fix"], "the run's end and the job record are one commit"
    rec = store.record
    assert rec["fix_pr"] == 77 and rec["holder"] is None and rec["read_from"] == "a" * 40
    assert rec["handed"] == [{"pr": 77, "read_from": READ_FROM}], "the run's own read_from, given back on a close"
    job = store.jobs_["pr-77"]
    assert (job["kind"], job["seat"], job["team"], job["stage"], job["holder"]) == (
        "fix",
        "unheld-pull-requests",
        "core",
        "fact-check",
        None,
    )
    assert (job["audit"], job["paths"], job["pr"], job["branch"]) == (REF, ["docs/**", "!docs/ledger/**"], 77, BRANCH)


def test_findings_filed_names_entries_and_its_fix_pull_request_together():
    store = Store(run())
    got = end(store, "findings-filed", "filed TD-12", fix=77, ids=given("TD-12"))
    assert got["went"] == "done" and store.record["fix_pr"] == 77


def test_under_batch_a_wording_only_run_ends_with_its_fix_pull_request_alone():
    """TD-3038's Log: under `batch:` `findings-filed --fix-pr <n>` with no entry and no `--filing` is a whole end, so
    `filing_refusal` and `end_refusal` let a fix pull request stand in for an entry."""
    assert flow3.batch_of(wise()["audits"][0]) == 5, "design-wise's docs audit batches by cause"
    store = Store(run())
    got = end(store, "findings-filed", "", fix=77, batch=5)
    assert got["went"] == "done" and store.writes == ["fix"]
    assert store.record["fix_pr"] == 77 and "filing" not in store.record and "filing_merge" not in store.record
    assert store.record["handed"] == [{"pr": 77, "read_from": READ_FROM}]


def test_under_batch_filings_rules_stand_beside_a_fix_pull_request():
    """`--filing`'s rules are kept: an entry named under `batch:` still needs its filing pull request, `--filing`
    still needs an entry, and both pull requests together are handed on."""
    with pytest.raises(stage_audit_end.Refused, match="names its filing pull request"):
        end(Store(run()), "findings-filed", "filed TD-12", fix=77, ids=given("TD-12"), batch=5)
    with pytest.raises(stage_audit_end.Refused, match="`--filing` goes with an entry named"):
        end(Store(run()), "findings-filed", "", fix=77, batch=5, filing=88, filed=(None, HEAD))
    store = Store(run())
    got = end(
        store, "findings-filed", "filed TD-12", fix=77, ids=given("TD-12"), batch=5, filing=88, filed=(None, HEAD)
    )
    assert got["went"] == "done" and store.writes == ["fix"]
    rec = store.record
    assert (rec["fix_pr"], rec["filing"], rec["filing_head"]) == (77, 88, HEAD)
    assert [i["pr"] for i in rec["handed"]] == [88, 77]


@pytest.mark.parametrize(
    "pr, local, words",
    [
        (fix_pr(files=("docs/glossary.md", "src/shiftlead/flow3.py")), HEAD, "changes `src/shiftlead/flow3.py`"),
        (fix_pr(files=("docs/ledger/TD-12.md",)), HEAD, "changes `docs/ledger/TD-12.md`"),
        (fix_pr(fork=True), HEAD, "is not open on this repo"),
        (fix_pr(state="MERGED"), HEAD, "is not open on this repo"),
        (fix_pr(branch="audit-fix/core/docs-audit/20261208T100000Z"), HEAD, "not from this run's fix branch"),
        (fix_pr(branch="td-12"), HEAD, "not from this run's fix branch"),
        (fix_pr(), "c" * 40, "push your work"),
        (fix_pr(precheck=False), HEAD, "precheck is not green"),
        (None, HEAD, "could not be read"),
    ],
)
def test_a_fix_pull_request_that_is_not_the_runs_is_refused_and_nothing_written(pr, local, words):
    store = Store(run())
    with pytest.raises(Refused, match=words):
        end(store, "findings-filed", "", fix=77, forge=Forge(pr, local=local))
    assert store.writes == [] and store.jobs_ == {}


@pytest.mark.parametrize("where", ["entries", "jobs"])
def test_a_fix_pull_request_an_open_record_names_is_refused(where):
    held = {"TD-5": {"pr": 77}} if where == "entries" else {"pr-77": {"pr": 77, "seat": "unheld-pull-requests"}}
    store = Store(run(), **{where: held})
    with pytest.raises(Refused, match="named by the open record"):
        end(store, "findings-filed", "", fix=77)
    assert store.writes == []


def test_fix_pr_is_refused_where_the_audit_has_no_fixes():
    doc = wise()
    del doc["audits"][0]["fixes"]
    store = Store(run())
    with pytest.raises(Refused, match="has no `fixes:`"):
        end(store, "findings-filed", "", fix=77, doc=doc)


def test_fix_pr_goes_with_findings_filed_alone():
    store = Store(run())
    with pytest.raises(Refused, match="`--fix-pr` is taken with `findings-filed` alone"):
        end(store, "nothing-found", "looked", fix=77)


@pytest.mark.parametrize(
    "outcome, reason, ids", [("findings-filed", "filed TD-12", given("TD-12")), ("nothing-found", "looked", ())]
)
def test_while_a_pull_request_is_open_from_the_fix_branch_an_end_that_does_not_name_it_is_refused(outcome, reason, ids):
    store = Store(run())
    forge = Forge(on_branch={BRANCH: fix_pr()})
    with pytest.raises(Refused, match=f"#77 is open from this run's fix branch `{BRANCH}`"):
        end(store, outcome, reason, forge=forge, ids=ids)
    assert store.writes == [] and forge.closed == []


def test_a_run_ending_other_with_a_fix_pull_request_open_closes_it_naming_the_end():
    store = Store(run())
    forge = Forge(on_branch={BRANCH: fix_pr()})
    got = end(store, "other", "the docs moved under me", forge=forge)
    assert got["went"] == "person"
    ((number, comment),) = forge.closed
    assert number == 77 and "`other`" in comment and "the docs moved under me" in comment
    assert store.record["ended"]["outcome"] == "other" and "fix_pr" not in store.record


def test_a_close_that_fails_refuses_the_end_before_the_board_line_so_the_retry_writes_one():
    class Failing(Forge):
        def close_pull_request(self, number, comment, branch):
            raise Refused("the forge did not answer (boom): try again")

    store, lines = Store(run()), []
    with pytest.raises(Refused, match="#77 could not be closed"):
        end(store, "other", "stuck", forge=Failing(on_branch={BRANCH: fix_pr()}), lines=lines)
    assert lines == [] and store.writes == []
    end(store, "other", "stuck", forge=Forge(), lines=lines)  # the retry: the pull request is closed by now
    assert len(lines) == 1 and store.record["ended"]["outcome"] == "other"


def test_a_second_run_at_the_same_base_is_told_a_branch_of_its_own_and_ends_beside_the_first_ones_open_pull_request():
    first_job = {
        "pr-77": {**stage_audit_end.fix_job(77, "core", "docs-audit", wise()["audits"][0]["fixes"], BRANCH, START)}
    }
    later = "2026-12-09T16:00:00Z"  # an hours clock on a quiet repo: the same base, a start of its own
    store = Store(run(started_at=later), jobs=first_job)
    forge = Forge(on_branch={BRANCH: fix_pr()})  # the first run's pull request, which a job holds in review
    got = end(store, "nothing-found", "the docs say what the code does", forge=forge)
    assert got["went"] == "done" and forge.closed == [] and store.jobs_ == first_job


# -- what the run's session is told on an offer again ----------------------------------------------------------------


def test_an_offer_again_after_a_loss_hands_the_session_the_runs_first_start(tmp_path):
    seen: list[dict] = []

    def start(team, key, base, came, freed=False, **kw):
        seen.append(kw)
        return f"s-{len(seen)}"

    reach = stage_audit_pass.AuditReach(start, lambda h, r: None, lambda h: False, lambda: "c0ffee", lambda *a: 0)
    rec = stage_audit.started("s-9", "beef", NOW - timedelta(hours=1))
    store = MemStore({("t", "docs"): rec})
    act = stage_audit.AuditAct("offer-again", "lost")
    f = stage_audit_pass.AuditFacts(now=NOW, started=("t",), may_start=True)
    made = stage_audit_pass._offer(store, "t", "docs", rec, act, f, reach, copy.deepcopy(rec))
    assert made.made and seen[0]["started_at"] == rec["started_at"]
    fresh = stage_audit_pass._offer(
        store, "t", "docs", None, stage_audit.AuditAct("start"), f, reach, store.audit("t", "docs")
    )
    assert fresh.made and seen[1]["started_at"] == stage_audit._stamp(NOW) == store.audit("t", "docs")["started_at"]


class MemStore:
    def __init__(self, audits):
        self.audits = copy.deepcopy(audits)

    def locked(self):
        return threading.RLock()

    def audit(self, team, key):
        return copy.deepcopy(self.audits.get((team, key)))

    def put_audit(self, team, key, record):
        self.audits[(team, key)] = copy.deepcopy(dict(record))

    def audit_versions(self, team, key):
        return iter(())


def test_a_run_rested_at_its_second_loss_closes_its_fix_pull_request():
    closed: list[tuple[str, str]] = []
    rec = {**stage_audit.started("s-9", "beef", NOW - timedelta(hours=1)), "offers": 2}
    store = MemStore({("t", "docs"): rec})
    reach = stage_audit_pass.AuditReach(
        lambda *a, **k: None,
        lambda h, r: None,
        lambda h: False,
        lambda: "c0ffee",
        lambda *a: 0,
        close_fix=lambda branch, why: closed.append((branch, why)),
    )
    act = stage_audit.AuditAct("rest", "lost")
    from shiftlead.stage_acts import Holder

    s = stage_audit.AuditReading(holder=Holder(ended=True), may_start=True)
    f = stage_audit_pass.AuditFacts(now=NOW, started=("t",), may_start=True)
    made = stage_audit_pass.make(store, "t", "docs", stage_audit.clock("1 days"), act, s, f, reach, was="s-9")
    assert made.made
    ((branch, why),) = closed
    assert branch == stage_audit.fix_branch("t", "docs", rec["started_at"]) and "lost twice" in why


# -- the fix job's moves ---------------------------------------------------------------------------------------------

JOB = "ao-repo-fact-check-job-pr-77"


def fix_record(stage="fact-check", holder=JOB, **kw) -> dict:
    record = stage_audit_end.fix_job(77, "core", "docs-audit", wise()["audits"][0]["fixes"], BRANCH, START)
    return {**record, "stage": stage, "holder": holder, "offers": 1, **kw}


class JobStore:
    def __init__(self, record):
        self.record = record
        self.writes: list[str] = []
        self.lock = threading.RLock()

    def locked(self):
        return self.lock

    def reading(self):
        return contextlib.nullcontext()

    def job(self, _key):
        return copy.deepcopy(self.record)

    def jobs(self):
        return {self.record["id"]: copy.deepcopy(self.record)}

    def put_job(self, record, why):
        self.record = copy.deepcopy(dict(record))
        self.writes.append(why)


@dataclass
class JobForge:
    pr: PullRequest
    local: str = HEAD
    at_base: dict[str, str] = field(default_factory=dict)
    posted: list = field(default_factory=list)

    def branch(self):
        return self.pr.branch

    def worktree_head(self):
        return self.local

    def fetched_head(self, _branch):
        return self.pr.head

    def post_review(self, number, body):
        self.posted.append((number, body))

    def pull_request(self, branch, number):
        return self.pr

    def text_at(self, path, ref):
        return self.at_base.get(path)


class Lines:
    def __init__(self):
        self.written: list[tuple[str, str]] = []

    def __call__(self, record, reason):
        self.written.append((record["id"], reason))
        return "9f9f9f9f"


def job_end(store, outcome, reason="", *, caller=JOB, forge=None, ids=(), lines=None, counts=None):
    return stage_job_end.end_job(
        store,
        "pr:77",
        caller,
        outcome,
        reason,
        wise(),
        forge or JobForge(fix_pr()),
        lines or Lines(),
        review_counts=counts,
        given=lambda: list(ids),
        ledger_dir="docs/ledger",
    )


def test_ship_at_the_to_stage_takes_the_stages_own_move_to_merge():
    store = JobStore(fix_record())
    got = job_end(store, "ship", counts=(0, 0))
    assert got["went"] == "merge" and store.record["waits"] == "merging"


def test_changes_wanted_at_the_to_stage_goes_to_the_stage_that_takes_other_entries_not_to_design():
    store = JobStore(fix_record())
    got = job_end(store, "changes-wanted", "the glossary says what the code does not", counts=(2, 1))
    assert got["went"] == "build", "Fact-check's changes-wanted names Design, a stage no job enters"
    r = store.record
    assert (r["stage"], r["holder"], r["counts"], r["moves"]) == ("build", None, {"fact-check:changes-wanted": 1}, 1)


def test_changes_wanted_past_its_limit_at_the_to_stage_goes_to_the_person():
    lines = Lines()
    store = JobStore(fix_record(counts={"fact-check:changes-wanted": 3}))
    got = job_end(store, "changes-wanted", "still wrong", counts=(1, 1), lines=lines)
    assert got["went"] == "person" and store.record["waits"] == "person"
    assert "reached its limit of 3" in lines.written[0][1]


def test_the_reworks_work_pushed_returns_the_job_to_the_to_stage():
    store = JobStore(fix_record(stage="build", holder="ao-repo-job-pr-77"))
    got = job_end(store, "work-pushed", caller="ao-repo-job-pr-77")
    assert got["went"] == "fact-check", (
        "Build's own work-pushed names Review: the docs go back to the stage that read them"
    )
    assert store.record["counts"] == {"build:work-pushed": 1}


@pytest.mark.parametrize(
    "files, words",
    [
        (("docs/glossary.md", "src/shiftlead/flow3.py"), "changes `src/shiftlead/flow3.py`"),
        (("docs/ledger/TD-12.md",), "changes `docs/ledger/TD-12.md`"),  # an existing entry's file
        (("docs/ledger/TD-99.md",), "changes `docs/ledger/TD-99.md`"),  # an id handed to nobody here
    ],
)
def test_the_reworks_end_refuses_a_code_file_and_an_existing_or_unhanded_entry(files, words):
    me = "ao-repo-job-pr-77"
    store = JobStore(fix_record(stage="build", holder=me, entered_at=START))
    forge = JobForge(fix_pr(files=files), at_base={"docs/ledger/TD-12.md": "existing"})
    with pytest.raises(Refused, match=words):
        job_end(store, "work-pushed", caller=me, forge=forge, ids=given("TD-12", by=me))
    assert store.writes == []


def test_the_reworks_end_accepts_a_new_entrys_file_under_an_id_handed_to_it():
    me = "ao-repo-job-pr-77"
    store = JobStore(fix_record(stage="build", holder=me, entered_at=START))
    forge = JobForge(fix_pr(files=("docs/glossary.md", "docs/ledger/TD-12.md")))
    got = job_end(store, "work-pushed", caller=me, forge=forge, ids=given("TD-12", by=me))
    assert got["went"] == "fact-check"


def test_a_second_reworks_end_accepts_the_entry_an_earlier_rework_filed():
    """TD-3039's finding: the job entered Build again after its first rework filed TD-12 (handed at 10:30), so the
    stage's `entered_at` is later than the id's hand-out; the job began before it, and the entry still counts."""
    me = "ao-repo-job-pr-77"
    earlier = [
        {"from": "fact-check", "outcome": "changes-wanted", "to": "build", "at": "2026-12-09T10:10:00Z"},
        {"from": "build", "outcome": "work-pushed", "by": me, "to": "fact-check", "at": "2026-12-09T11:00:00Z"},
        {"from": "fact-check", "outcome": "changes-wanted", "to": "build", "at": "2026-12-09T11:30:00Z"},
    ]
    record = fix_record(stage="build", holder=me, entered_at="2026-12-09T12:00:00Z", history=earlier)
    assert record["opened_at"] == START
    forge = JobForge(fix_pr(files=("docs/glossary.md", "docs/ledger/TD-12.md")))
    got = job_end(JobStore(record), "work-pushed", caller=me, forge=forge, ids=given("TD-12", by=me))
    assert got["went"] == "fact-check"
    old = {k: v for k, v in record.items() if k != "opened_at"}  # written before the job kept when it began
    got = job_end(JobStore(old), "work-pushed", caller=me, forge=forge, ids=given("TD-12", by=me))
    assert got["went"] == "fact-check", "the first move's time stands in for a record with no opened_at"


@pytest.mark.parametrize(
    "record, began",
    [
        ({"opened_at": "A", "history": [{"at": "B"}], "entered_at": "C"}, "A"),
        ({"history": [{"at": "B"}], "entered_at": "C"}, "B"),
        ({"history": [], "entered_at": "C"}, "C"),
    ],
)
def test_a_fix_job_began_at_its_kept_time_else_its_first_move_else_its_stage_entry(record, began):
    assert stage_job_end.job_began(record) == began


def test_an_id_handed_to_another_session_or_before_the_job_began_does_not_count():
    me = "ao-repo-job-pr-77"
    store = JobStore(fix_record(stage="build", holder=me, entered_at="2026-12-09T12:00:00Z"))
    forge = JobForge(fix_pr(files=("docs/ledger/TD-12.md",)))
    for ids in (given("TD-12", by="ao-repo-other"), given("TD-12", by=me, at="2026-12-09T09:00:00Z")):
        with pytest.raises(Refused, match="changes `docs/ledger/TD-12.md`"):
            job_end(store, "work-pushed", caller=me, forge=forge, ids=ids)


def merging(**kw) -> dict:
    return fix_record(
        holder=None, waits="merging", merging={"head": HEAD, "stage": "fact-check", "outcome": "ship"}, **kw
    )


def test_a_refused_merge_sends_the_fix_job_to_the_stage_that_takes_other_entries():
    store = JobStore(merging())
    got = stage_job_merge.run(
        store, "pr-77", HEAD, wise(), lambda pr, head: {"verdict": "fail", "failed": ["ci"]}, None, Lines()
    )
    assert got.made
    r = store.record
    assert (r["stage"], r["waits"], r["counts"]) == ("build", None, {"fact-check:refused": 1})


def test_a_refused_merge_past_its_limit_goes_to_the_person():
    store = JobStore(merging(counts={"fact-check:refused": 3}))
    lines = Lines()
    gate = lambda pr, head: {"verdict": "fail", "failed": ["ci"]}  # noqa: E731
    assert stage_job_merge.run(store, "pr-77", HEAD, wise(), gate, None, lines).made
    assert store.record["waits"] == "person" and "reached its limit" in lines.written[0][1]


# -- the seat's pass takes it ----------------------------------------------------------------------------------------


class Reach:
    def __init__(self):
        self.started: list[tuple[str, str | None]] = []

    def reach(self) -> JobReach:
        def start(record, came, freed=False):
            self.started.append((record["stage"], came))
            return f"s-{len(self.started)}"

        return JobReach(start, lambda h, ref: None, lambda r, why: "aaaa0001", lambda i: None, lambda h: False)


class PassStore(JobStore):
    def jobs(self):
        return {self.record["id"]: copy.deepcopy(self.record)}


def pass_facts(**kw):
    base = {"now": NOW, "live": {"pr-77"}, "started": ("core",), "docs": {"core": wise()}, "may_start": True}
    return stage_job_pass.JobFacts(**{**base, **kw})


def test_the_accepted_record_is_offered_a_review_session_at_the_to_stage():
    store, w = PassStore(fix_record(holder=None)), Reach()
    (step,) = stage_job_pass.seat_pass(store, "unheld-pull-requests", {}, pass_facts(), w.reach())
    assert (step.act.name, step.act.case) == ("offer", "review") and w.started == [("fact-check", None)]
    assert store.record["holder"] == "s-1"


def test_after_changes_wanted_its_rework_waits_while_another_job_session_of_the_seat_is_live():
    from sessionorc.models import ProgressEntry, Session

    other = stage_job.new_job("unheld-pull-requests", 41, "core", "2026-12-08T00:00:00Z")
    other = {**other, "holder": "busy-1", "stage": None}
    busy = Session(id="busy-1", name="busy-1", dir="/r", kind="agent", adapter="claude-code", state="working")
    busy.created = busy.turn_at = (NOW - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    busy.progress = [ProgressEntry(ref="pr:41", at=(NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))]

    class Two(PassStore):
        def jobs(self):
            return {self.record["id"]: copy.deepcopy(self.record), "pr-41": copy.deepcopy(other)}

    rework = fix_record(stage="build", holder=None)
    store, w = Two(rework), Reach()
    live = {"pr-77", "pr-41"}
    steps = stage_job_pass.seat_pass(
        store, "unheld-pull-requests", {}, pass_facts(live=live, sessions={"busy-1": busy}), w.reach()
    )
    assert w.started == [] and all(s.act is None for s in steps)
    store2, w2 = PassStore(rework), Reach()
    (step,) = stage_job_pass.seat_pass(store2, "unheld-pull-requests", {}, pass_facts(), w2.reach())
    assert (step.act.name, step.act.case) == ("offer", "") and w2.started == [("build", None)]


# -- the trigger for pull requests nobody holds skips it --------------------------------------------------------------


def order(number: int) -> dict:
    return {"id": f"pr:{number}", "pr": number, "pr_order": True, "red_since": "2026-12-09T09:00:00Z"}


def test_the_trigger_skips_a_fix_branchs_pull_request_while_its_run_holds_the_lease_and_the_fix_jobs():
    orders = [order(77), order(78), order(79)]
    jobs = {"pr-78": fix_record(stage="fact-check", holder=None, id="pr-78", object="78", pr=78)}
    got = stage_job.pr_objects(orders, {}, jobs, fixing={77})
    assert set(got) == {"pr-79"}


def test_fixing_names_the_open_pull_requests_of_the_fix_branches_whose_runs_hold_their_lease():
    held = {**run(), "holder": "s-1"}
    done = {**run(started_at="2026-12-08T10:00:00Z"), "holder": None}

    class S:
        def audit(self, team, key):
            return held if key == "docs-audit" else done

    rows = [
        {"number": 77, "state": "open", "branch": BRANCH},
        {"number": 76, "state": "open", "branch": "audit-fix/core/docs-audit/20261208T100000Z"},
        {"number": 75, "state": "merged", "branch": BRANCH},
        {"number": 74, "state": "open", "branch": "td-74"},
    ]
    assert stage_job_tick.fixing(S(), ["core"], {"core": wise()}, rows) == {77}
    assert stage_job_tick.fixing(S(), ["core"], {"core": {"stages": []}}, rows) == frozenset()


# -- the forge's reading of a handed pull request is bounded ----------------------------------------------------------


def test_a_handed_pull_requests_state_is_read_from_the_forge_at_most_every_few_minutes(monkeypatch):
    from shiftlead import stage_end

    asked: list[int] = []
    states = {"now": "OPEN"}

    class Facts:
        def __init__(self, root):
            pass

        def pull_request(self, branch, number):
            asked.append(number)
            return fix_pr(number=number, state=states["now"])

    monkeypatch.setattr(stage_end, "ForgeFacts", Facts)
    monkeypatch.setattr(stage_audit_pass, "_STATES", {})
    clock = {"t": 0.0}
    monkeypatch.setattr(stage_audit_pass.time, "monotonic", lambda: clock["t"])
    read = stage_audit_pass.pr_state("/r")
    assert [read(77), read(77)] == ["OPEN", "OPEN"] and asked == [77]
    clock["t"] += stage_audit_pass.STATE_EVERY
    states["now"] = "MERGED"
    assert read(77) == "MERGED" and asked == [77, 77]
    clock["t"] += 10 * stage_audit_pass.STATE_EVERY
    assert read(77) == "MERGED" and asked == [77, 77], "a merged state is final"


def test_no_run_hands_on_another_logins_fix_pull_request():
    """TD-3150, design §4.9c *Work in flight*: refused naming whose it is, or that the login is unread."""
    paths = ["docs/**"]
    assert stage_audit_end.fix_refusal(fix_pr(), 77, BRANCH, HEAD, paths) is None
    theirs = fix_pr(outside="author m is not the home's")
    said = "#77 is not the org's own: author m is not the home's"
    assert stage_audit_end.fix_refusal(theirs, 77, BRANCH, HEAD, paths) == said
    unread = fix_pr(outside="the home's login is unread")
    assert stage_audit_end.fix_refusal(unread, 77, BRANCH, HEAD, paths) == "the home's login is unread: try again"
