"""An audit's run adds findings to an open entry that no build has begun, in place of filing another (design §4.9c *A
later run adds to an open entry in place of filing another*, TD-4408): the test *can it still be added to*, the run's
end, the merge of its filing pull request, a `filing` job's end and merge, and the words a run is told."""

from __future__ import annotations

import copy
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from shiftlead import (
    findings,
    flow3,
    stage_audit,
    stage_audit_add,
    stage_audit_pass,
    stage_end,
    stage_job,
    stage_job_end,
    stage_tick,
)
from shiftlead.stage_audit_add import cannot_add, claimed_refs
from shiftlead.stage_audit_end import end_audit
from shiftlead.stage_audit_start import _batched
from shiftlead.stage_job_end import end_job
from shiftlead.stage_job_merge import run as merge_job

pytestmark = pytest.mark.unit

ME = "ao-repo-audit-core-docs"
REF = "audit:core/docs"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
START = "2026-12-09T10:00:00Z"
HEAD = "f" * 40
CODE = "def entry_role(x):\n    return x\n"
CAUSE = "src/x.py entry_role"
CAP = flow3.Batch(5, 2)
LEDGER = "docs/ledger"


def line(n: int, path: str = "src/x.py", cause: str = CAUSE) -> str:
    return f"- {path}:{n} — finding {n} (Cause: {cause})"


def entry(
    tid: str, found: list[str], *, group: str | None = "code — a helper", kind: str = "build", blocked: str = ""
) -> str:
    head = f"## {tid}: t\n\n**Priority:** Low\n**Kind:** {kind}\n"
    head += f"**Blocked by:** {blocked}\n" if blocked else ""
    said = f"**Group:** {group}\n\n" if group else ""
    return f"{head}\n{said}**Findings:** " + "\n".join(found) + "\n\n**Fix:** x\n"


def path(tid: str, *, archived: bool = False) -> str:
    return f"{LEDGER}/{'archive/' if archived else ''}{tid}.md"


class Forge:
    """The default branch's files and the pull request's head's, with the pull request's changed files."""

    def __init__(self, base: dict[str, str], head: dict[str, str], files: list[str] | None = None):
        self.base = {"src/x.py": CODE, **base}
        self.head = {**self.base, **head}
        self.files = tuple(files if files is not None else head)

    def pull_request(self, _branch, number):
        return stage_end.PullRequest(number or 7, HEAD, "b", "OPEN", False, True, self.files, base="main")

    def text_at(self, p, ref):
        return (self.head if ref == HEAD else self.base).get(p)

    def open_texts(self, *_a):
        return [t for p, t in self.base.items() if p.startswith(f"{LEDGER}/TD-")]

    def worktree_head(self):
        return HEAD

    def branch(self):
        return "b"

    def post_review(self, *_a):
        pass


class Store:
    def __init__(self, run=None, entries=None, job=None):
        self.run = run if run is not None else {"started_at": START, "holder": ME, "base": "b" * 40, "offers": 1}
        self.records = entries or {}
        self.record = job
        self.writes: list[dict] = []

    def locked(self):
        return threading.RLock()

    def beside(self):
        return False

    def entry(self, tid):
        return self.records.get(tid)

    def entries(self):
        return dict(self.records)

    def audit(self, team, key):
        return copy.deepcopy(self.run)

    def audits(self):
        return {("core", "docs"): copy.deepcopy(self.run)}

    def put_audit(self, team, key, record, **_kw):
        self.run = copy.deepcopy(dict(record))
        self.writes.append(self.run)

    def job(self, _key):
        return copy.deepcopy(self.record)

    def put_job(self, record, why, **_kw):
        self.record = copy.deepcopy(dict(record))


OLD = [line(1), line(2)]
TD1 = path("TD-1")


def adds(new: list[str] | None = None, *, base: str | None = None, head: str | None = None) -> Forge:
    """A filing pull request that only adds `new` lines to TD-1, which stands on the default branch with two."""
    base = entry("TD-1", OLD) if base is None else base
    head = entry("TD-1", [*OLD, *(new or [line(3)])]) if head is None else head
    return Forge({TD1: base}, {TD1: head})


@pytest.fixture
def root(tmp_path_factory) -> str:
    """A checkout whose ledger is a directory."""
    at = tmp_path_factory.mktemp("repo")
    (at / LEDGER).mkdir(parents=True)
    return str(at)


@pytest.fixture
def checked(monkeypatch, tmp_path):
    """The real `_check_filing`, on a forge a test writes and its open entries."""

    (tmp_path / LEDGER).mkdir(parents=True)

    def make(forge: Forge, store: Store, claimed=()):
        monkeypatch.setattr(stage_end, "_open_entries", forge.open_texts)

        def check_filing(named, n, run, cap, mine):
            return stage_end._check_filing(forge, str(tmp_path), store, named, n, run, cap, mine, claimed)

        return check_filing

    return make


def end(store: Store, check_filing, reason: str = "TD-1", mine=()):
    return end_audit(
        store,
        REF,
        ME,
        "findings-filed",
        reason,
        team="core",
        given=lambda: [{"id": t, "by": ME, "at": "2026-12-09T10:30:00Z"} for t in mine],
        now=lambda: NOW,
        filing=7,
        cap=lambda _t, _k: CAP,
        check_filing=check_filing,
    )


def refused(checked, forge: Forge, *, store: Store | None = None, claimed=(), reason="TD-1", mine=()) -> str:
    store = store or Store()
    with pytest.raises(stage_end.Refused) as e:
        end(store, checked(forge, store, claimed), reason, mine)
    assert store.writes == []
    return str(e.value)


def test_a_run_that_only_adds_to_an_open_entry_ends_and_the_home_merges_it(checked, root):
    store = Store()
    assert end(store, checked(adds(), store))["went"] == "done"
    assert store.run["filing"] == 7 and store.run["filing_head"] == HEAD
    begun = stage_audit_add.merge_check(store, root, lambda: (), adds())
    calls = []
    r = stage_audit_pass.AuditReach(
        start=lambda *_a, **_k: None,
        claim=lambda *_a: None,
        end=lambda _h: None,
        head=lambda: None,
        merged_since=lambda *_a: None,
        gate=lambda n, h: {"verdict": "pass"},
        land=lambda n, h: calls.append((n, h)) or None,
        begun=begun,
    )
    got = stage_audit_pass.land_filing(store, "core", "docs", store.run, r, NOW)
    assert calls == [(7, HEAD)] and got["filing_gate"]["outcome"] == "merged"


def test_a_line_added_needs_its_own_cause_and_the_old_ones_are_not_read_again(checked):
    old = [line(1, cause="#1"), line(2, cause="#1")]  # causes of an earlier run's range
    store = Store()
    forge = Forge({TD1: entry("TD-1", old)}, {TD1: entry("TD-1", [*old, line(3)])})
    assert end(store, checked(forge, store))["went"] == "done"
    assert "`no.py` is no file" in refused(checked, adds([line(3, cause="no.py words")]))


@pytest.mark.parametrize(
    ("base", "record", "claimed", "said"),
    [
        (entry("TD-1", OLD), {"closed_at": None}, (), "has an open stage record"),
        (entry("TD-1", OLD), None, ("TD-1",), "is claimed by a live session"),
        (entry("TD-1", OLD, blocked="TD-9"), None, (), "has a blocker"),
        (entry("TD-1", OLD, group=None), None, (), "has no `**Group:**`"),
        (entry("TD-1", OLD, kind="design-first"), None, (), "is `Kind: design-first`"),
    ],
)
def test_an_entry_that_cannot_be_added_to_is_refused_naming_it_and_why(checked, base, record, claimed, said):
    store = Store(entries={"TD-1": record} if record is not None else {})
    got = refused(checked, adds(base=base), store=store, claimed=claimed)
    assert "TD-1" in got and said in got and "new entry" in got


def test_a_closed_stage_record_holds_nothing(checked):
    store = Store(entries={"TD-1": {"closed_at": "2026-12-01T00:00:00Z"}})
    assert end(store, checked(adds(), store))["went"] == "done"


def test_an_archived_entry_cannot_be_added_to(checked):
    archived = path("TD-1", archived=True)
    forge = Forge({archived: entry("TD-1", OLD)}, {TD1: entry("TD-1", [*OLD, line(3)])}, [TD1])
    got = refused(checked, forge)
    assert "TD-1 is no open entry on the default branch" in got


@pytest.mark.parametrize(
    "now",
    [
        [line(1), line(3)],  # an old line taken out
        [line(1), line(2).replace("finding", "another"), line(3)],  # one changed
        [line(3), *OLD],  # not after them
        [line(1)],  # nothing added
    ],
)
def test_an_old_line_changed_or_taken_out_is_refused(checked, now):
    assert "word for word and in order" in refused(checked, adds(head=entry("TD-1", now)))


def test_past_either_limit_with_the_new_lines_is_refused(checked):
    assert "holds 6 findings, past the limit of 5" in refused(checked, adds([line(n) for n in range(3, 7)]))
    got = refused(checked, adds([line(3, "src/y.py"), line(4, "src/z.py")]))
    assert "names 3 files, past the limit of 2" in got


def test_the_kind_stays_unchanged(checked):
    head = entry("TD-1", [*OLD, line(3)], group="behaviour — a helper")
    assert "is `behaviour`" in refused(checked, adds(head=head))
    head = entry("TD-1", [*OLD, line(3)], group="documents — a helper")
    assert "its `**Group:**` kind stands" in refused(checked, adds(head=head))


def test_a_list_lengthened_and_not_named_is_refused(checked):
    new = path("TD-12")
    forge = Forge({TD1: entry("TD-1", OLD)}, {TD1: entry("TD-1", [*OLD, line(3)]), new: entry("TD-12", [line(9)])})
    got = refused(checked, forge, reason="TD-12", mine=("TD-12",))
    assert "changes the findings of TD-1, which the end does not name" in got


def test_a_named_entry_neither_filed_nor_added_to_is_refused(checked):
    got = refused(checked, adds(), reason="TD-1 TD-2")
    assert "TD-2 was not filed in this run" in got


def fresh(*, blocked_old: str = "", record=None):
    """A new entry TD-12 beside the open TD-1, of one kind with a file in common and inside the limit together."""
    forge = Forge(
        {TD1: entry("TD-1", OLD, blocked=blocked_old)}, {path("TD-12"): entry("TD-12", [line(9)])}, [path("TD-12")]
    )
    return forge, Store(entries={"TD-1": record} if record is not None else {})


def test_a_new_entry_that_would_fit_in_one_that_can_be_added_to_is_refused(checked):
    forge, store = fresh()
    got = refused(checked, forge, store=store, reason="TD-12", mine=("TD-12",))
    assert "TD-12 and TD-1 would fit in one entry" in got and "add your lines to TD-1" in got


@pytest.mark.parametrize(("blocked", "record"), [("TD-9", None), ("", {"closed_at": None})])
def test_a_new_entry_beside_one_that_cannot_be_added_to_is_taken(checked, blocked, record):
    forge, store = fresh(blocked_old=blocked, record=record)
    assert end(store, checked(forge, store), "TD-12", ("TD-12",))["went"] == "done"


def test_two_entries_that_stood_before_the_run_are_never_refused_for_each_other(checked):
    """TD-1 is added to; TD-2 stood beside it and would fit in one with it."""
    forge = Forge(
        {TD1: entry("TD-1", OLD), path("TD-2"): entry("TD-2", [line(7)])},
        {TD1: entry("TD-1", [*OLD, line(3)])},
    )
    store = Store()
    assert end(store, checked(forge, store))["went"] == "done"


def test_a_claim_is_read_as_a_lease_of_this_repo():
    at = NOW - timedelta(hours=1)

    def session(ref, *, repo="/r/core", state="idle", source="declared", when=at):
        row = {"ref": ref, "status": "claimed", "source": source, "at": when.strftime("%Y-%m-%dT%H:%M:%SZ")}
        return {"state": state, "repo": repo, "progress": [row]}

    sessions = [
        session("TD-1"),
        session("TD-2", repo="/r/other"),
        session("TD-3", state="exited"),
        session("TD-4", source="derived"),
        session("TD-5", when=NOW - timedelta(hours=13)),
        session("core#TD-6", repo="/r/other"),
    ]
    assert claimed_refs(sessions, "/r/core", ["TD-7", "other#TD-8"], NOW) == {"TD-1", "TD-006", "TD-7"}
    assert cannot_add("TD-1", entry("TD-1", OLD), None, {"TD-1"}) == "TD-1 is claimed by a live session"
    assert cannot_add("TD-1", entry("TD-1", OLD), None, {"TD-2"}) is None


def merging() -> dict:
    run = {"started_at": START, "holder": ME, "base": "b" * 40}
    return stage_audit.finished(run, "findings-filed", "TD-1", NOW, filing=7, filing_head=HEAD)


def test_an_entry_begun_between_the_end_and_the_merge_leaves_the_filing_unmerged(root):
    store = Store(merging(), entries={"TD-1": {"closed_at": None}})
    calls = []
    r = stage_audit_pass.AuditReach(
        start=lambda *_a, **_k: None,
        claim=lambda *_a: None,
        end=lambda _h: None,
        head=lambda: None,
        merged_since=lambda *_a: None,
        gate=lambda n, h: {"verdict": "pass"},
        land=lambda n, h: calls.append(n) or None,
        begun=stage_audit_add.merge_check(store, root, lambda: (), adds()),
    )
    got = stage_audit_pass.land_filing(store, "core", "docs", store.run, r, NOW)
    assert calls == [] and got["filing_gate"]["outcome"] == "refused"
    assert "TD-1 has an open stage record" in got["filing_gate"]["reason"]


def test_a_ledger_that_cannot_be_read_at_the_merge_is_no_reading(root):
    class Broken(Forge):
        def text_at(self, p, ref):
            raise stage_end.Refused("the forge did not answer")

    forge = Broken({}, {TD1: ""})
    store = Store(merging())
    r = stage_audit_pass.AuditReach(
        start=lambda *_a, **_k: None,
        claim=lambda *_a: None,
        end=lambda _h: None,
        head=lambda: None,
        merged_since=lambda *_a: None,
        gate=lambda n, h: {"verdict": "pass"},
        land=lambda n, h: pytest.fail("merged with the ledger unread"),
        begun=stage_audit_add.merge_check(store, root, lambda: (), forge),
    )
    assert stage_audit_pass.land_filing(store, "core", "docs", store.run, r, NOW) is None
    assert stage_audit.filing_merging(store.run) == 7


FLOW = {
    "format": 3,
    "name": "t",
    "max-moves": 25,
    "stages": [
        {"name": "Design", "does": "design", "model": "opus", "takes": "design-first", "work-pushed": "build"},
        {
            "name": "Build",
            "does": "build",
            "model": "opus",
            "takes": "any",
            "work-pushed": {"to": "merge", "refused": "build"},
        },
    ],
}


def job(**kw) -> dict:
    record = stage_job.new_job("unheld-pull-requests", 7, "core", "2026-12-09T00:00:00Z", kind="filing")
    return {**record, "holder": ME, "offers": 1, **kw}


def test_a_filing_jobs_end_is_refused_while_the_pull_request_still_lengthens_a_begun_entry(root):
    run = stage_audit.filing_ended(merging(), "refused", "begun", NOW)
    store = Store(run, entries={"TD-1": {"closed_at": None}}, job=job())
    forge = adds()
    begun = stage_audit_add.merge_check(store, root, lambda: (), forge)
    with pytest.raises(stage_end.Refused, match="TD-1 has an open stage record"):
        end_job(store, "pr:7", ME, "work-pushed", "", FLOW, forge, begun=begun)
    cured = Forge(forge.base, {path("TD-13"): entry("TD-13", [line(3)])}, [path("TD-13")])
    begun = stage_audit_add.merge_check(store, root, lambda: (), cured)
    assert end_job(store, "pr:7", ME, "work-pushed", "", FLOW, cured, begun=begun)["went"] == "merge"


def test_a_filing_jobs_merge_makes_the_test_again(root):
    record = job(holder=None, waits="merging", pr=7, merging={"head": HEAD, "stage": "build", "outcome": "work-pushed"})
    store = Store(merging(), entries={"TD-1": {"closed_at": None}}, job=record)
    got = merge_job(
        store,
        "pr-7",
        HEAD,
        FLOW,
        lambda n, h: {"verdict": "pass"},
        lambda n, h: pytest.fail("merged"),
        NOW,
        begun=stage_audit_add.merge_check(store, root, lambda: (), adds()),
    )
    assert got.made and store.record["stage"] == "build" and store.record["holder"] is None
    assert "TD-1 has an open stage record" in store.record["history"][-1]["reason"]


def test_a_pull_request_that_is_no_audits_filing_is_not_tested(root):
    store = Store({"started_at": START}, entries={"TD-1": {"closed_at": None}})
    assert stage_audit_add.merge_check(store, root, lambda: (), adds())(7) is None


def test_a_build_offered_in_the_moment_of_the_merge_is_refused_at_its_end_naming_the_line():
    """The line merged onto the default branch after the build branched: its `work-pushed` reads the list as the
    default branch holds it (TD-4406's check)."""
    base = entry("TD-1", [*OLD, line(3)])
    head = entry("TD-1", [f"{x} → fixed" for x in OLD])
    got = findings.refusal("TD-1", head, base, lambda _i: None, lambda _i: None)
    assert got is not None and line(3) in got


def test_a_coverage_line_in_an_open_entrys_list_counts_as_filed(monkeypatch, tmp_path):
    forge = adds()
    (tmp_path / LEDGER).mkdir(parents=True)
    monkeypatch.setattr(stage_end, "_open_entries", forge.open_texts)
    store = Store()
    store.jobs = dict
    wheres, _goals, _body = stage_end._read_findings(forge, str(tmp_path), store, ["TD-1"], None, HEAD)
    assert "src/x.py:3" in wheres and "src/x.py:1" in wheres


def test_a_run_is_told_to_look_for_an_open_entry_first_and_what_to_do_at_each_refusal():
    said = _batched(CAP, "file each")
    assert "Before you file a new entry, look for an open one" in said
    assert "cannot be added to, or was not named" in said and "would fit in one" in said


@pytest.mark.parametrize("now", [[OLD[0]], [OLD[0], line(9)], [line(1), "- reworded", line(3)]])
def test_a_filing_jobs_end_and_merge_refuse_an_old_line_changed_or_taken_out(root, now):
    forge = adds(head=entry("TD-1", now))
    for records in ({}, {"TD-1": {"closed_at": None}}):
        why = stage_audit_add.merge_check(Store(merging(), entries=records), root, lambda: (), forge)(7)
        assert why is not None and "TD-1" in why


def test_lines_a_filing_job_adds_to_an_open_entry_count_as_filed(monkeypatch, tmp_path):
    forge = adds()
    (tmp_path / LEDGER).mkdir(parents=True)
    monkeypatch.setattr(stage_end, "_open_entries", forge.open_texts)
    store = Store()
    store.jobs = lambda: {"pr-7": job(object="7")}
    wheres, _goals, _body = stage_end._read_findings(forge, str(tmp_path), store, [], None, None)
    assert "src/x.py:3" in wheres


def claiming(ref: str) -> dict:
    held = {"ref": ref, "status": "claimed", "source": "declared", "at": datetime.now(UTC).isoformat()}
    return {"id": "s-1", "state": "working", "repo": None, "progress": [held]}


@pytest.mark.parametrize("where", ["here", "another home"])
def test_the_ticks_merge_check_reads_this_homes_claims_and_other_homes(monkeypatch, root, where):
    monkeypatch.setattr(stage_end, "ForgeFacts", lambda _root: adds())
    there = SimpleNamespace(claims=[SimpleNamespace(ref="TD-1")] if where == "another home" else [])
    sessions = [claiming("TD-1")] if where == "here" else []
    check = stage_tick._begun(lambda _method: sessions, Store(merging()), Path(root), there)
    assert "TD-1 is claimed by a live session" in check(7)


def test_an_end_hands_a_filing_jobs_check_the_claims_of_this_home_and_others(monkeypatch, root):
    store = Store(merging())
    monkeypatch.setattr(stage_end, "StageStore", lambda _root: store)
    monkeypatch.setattr(stage_end, "ForgeFacts", lambda *_a: adds())
    monkeypatch.setattr(stage_end, "_not_this_homes", lambda *_a: None)
    monkeypatch.setattr(stage_end.homes, "read", lambda _store: None)
    theirs = SimpleNamespace(claims=[SimpleNamespace(ref="TD-1")])
    monkeypatch.setattr(stage_end.homes, "elsewhere", lambda *_a: theirs)
    monkeypatch.setattr(stage_job_end, "end_job", lambda *_a, begun, **_k: {"refused": begun(7)})
    store.flow = lambda _team: "format: 3\nname: t\nstages: []\n"
    got = stage_end.call(
        root=root, directory=root, team="core", tid="pr:7", caller=ME, outcome="work-pushed", reason="", home="h"
    )
    assert "TD-1 is claimed by a live session" in got["refused"]
