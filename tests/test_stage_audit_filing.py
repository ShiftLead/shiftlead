"""An audit's findings worked together share an entry, filed in one pull request (design §4.9c *Findings worked together
share an entry*, TD-3038, TD-4407): the flow's `batch:` key, the end's `--filing` check, the record it writes, the
gate's merge of the filing pull request, the unheld-pull-request trigger skipping it meanwhile, and the words a run is
told."""

from __future__ import annotations

import copy
import threading
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from shiftlead import flow3, stage_audit, stage_audit_filing, stage_audit_pass, stage_audit_start, stage_end, stage_job
from shiftlead.stage_audit_end import end_audit, filing_refusal
from shiftlead.stage_audit_filing import Filing, refusal, section
from shiftlead.stage_end import Refused

pytestmark = pytest.mark.unit

ME = "ao-repo-audit-core-docs"
REF = "audit:core/docs"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
START = "2026-12-09T10:00:00Z"
HEAD = "f" * 40
CODE = "def entry_role(x):\n    return x\n"


CAP = flow3.Batch(15, 3)
CAUSE = "src/x.py entry_role"


def lines(n: int, *, cause: str = CAUSE, files: tuple[str, ...] = ("src/x.py",)) -> list[str]:
    return [f"- {files[i % len(files)]}:{i + 1} — finding {i} (Cause: {cause})" for i in range(n)]


def entry(
    tid: str,
    cause: str = CAUSE,
    n: int = 1,
    *,
    group: str | None = "code — a helper",
    kind: str = "build",
    blocked: str = "",
    found: list[str] | None = None,
) -> str:
    """An entry's file as `ledger.py edit` writes its sections: a list's first item on the header's line."""
    found = lines(n, cause=cause) if found is None else found
    head = f"## {tid}: t\n\n**Priority:** Low\n**Kind:** {kind}\n"
    head += f"**Blocked by:** {blocked}\n" if blocked else ""
    said = f"**Group:** {group}\n\n" if group else ""
    findings = "**Findings:** " + "\n".join(found) if found else "**Findings:**"
    return f"{head}\n{said}{findings}\n\n**Fix:** x\n"


def covered(tid: str, cause: str, n: int, *, cite: str | None = None) -> str:
    """A `coverage goal` or `coverage waivers` entry: its `**Cause:**` line and no `**Group:**`."""
    found = "\n".join(lines(n, cause=cite or cause))
    return f"## {tid}: t\n\n**Priority:** Low\n\n**Findings:** {found}\n\n**Cause:** {cause}\n\n**Fix:** x\n"


def check(entries: dict[str, str], *, cap=CAP, added=None, state="OPEN", merged=frozenset({5700})):
    files = {"src/x.py": CODE}
    pr = Filing(7, state, HEAD, False, tuple(entries) if added is None else tuple(added))
    return refusal(list(entries), pr, 7, cap, entries.get, files.get, lambda: set(merged))


def test_fifteen_findings_of_different_causes_in_three_files_are_accepted():
    found = [
        f"- src/{'abc'[i % 3]}.py:{i + 1}-{i + 2} — finding {i} (Cause: {CAUSE if i % 2 else '#5700'})"
        for i in range(15)
    ]
    assert check({"TD-1": entry("TD-1", found=found)}) is None


def test_a_sixteenth_finding_and_a_fourth_file_are_refused():
    got = check({"TD-1": entry("TD-1", n=16)})
    assert "TD-1 holds 16 findings, past the limit of 15" in got
    got = check({"TD-1": entry("TD-1", found=lines(4, files=("a.py", "b.py", "c.py", "d.py")))})
    assert "TD-1 names 4 files, past the limit of 3" in got


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (entry("TD-1", group=None), "has no `**Group:**`"),
        (entry("TD-1", group="wording — a helper"), "the kind `wording`, not one of"),
        (entry("TD-1", group="code"), "is one line, `<kind> — <what the findings share>`"),
        (entry("TD-1", n=2, group="behaviour — a helper"), "is `behaviour` and holds 2 findings"),
        (entry("TD-1", n=2, kind="design-first"), "is `design-first` and holds 2 findings"),
        (entry("TD-1", "src/x.py"), "bare path"),
        (entry("TD-1", "coverage goal"), "never a finding's in a group"),
        (entry("TD-1", found=[]), "has no `**Findings:**`"),
        (entry("TD-1", found=["- src/x.py — no cause"]), "no finding's line"),
    ],
)
def test_an_entry_out_of_form_is_refused_naming_it_and_the_fact(text, said):
    got = check({"TD-1": text})
    assert got is not None and said in got and "TD-1" in got


def test_an_entry_in_the_old_form_is_refused_with_the_new_form_named():
    old = f"## TD-1: t\n\n**Cause:** {CAUSE}\n\n**Findings:** {lines(1)[0]}\n"
    got = check({"TD-1": old})
    assert "**Group:**" in got and "each with its own cause" in got


def test_a_blank_line_in_the_list_does_not_hide_the_lines_after_it():
    found = lines(16)
    assert "holds 16 findings" in check({"TD-1": entry("TD-1", found=[*found[:2], "", *found[2:]])})


def test_two_entries_of_one_kind_with_a_file_in_common_that_fit_in_one_are_refused():
    got = check({"TD-1": entry("TD-1", n=2), "TD-2": entry("TD-2", "#5700", 3)})
    assert "TD-1 and TD-2 would fit in one entry" in got and "`src/x.py`" in got


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (entry("TD-1", n=8), entry("TD-2", n=8)),  # together past the findings
        (
            entry("TD-1", found=lines(2, files=("src/x.py", "b.py"))),
            entry("TD-2", found=lines(3, files=("src/x.py", "c.py", "d.py"))),
        ),  # together past the files
        (entry("TD-1"), entry("TD-2", found=lines(1, files=("other.py",)))),  # no file in common
        (entry("TD-1"), entry("TD-2", group="documents — a helper")),
        (entry("TD-1", group="behaviour — a"), entry("TD-2", group="behaviour — b")),
        (entry("TD-1", kind="design-first"), entry("TD-2")),
        (entry("TD-1", blocked="TD-9"), entry("TD-2")),
    ],
)
def test_two_entries_that_would_not_fit_in_one_are_taken(a, b):
    assert check({"TD-1": a, "TD-2": b}) is None


@pytest.mark.parametrize(
    ("cause", "said"),
    [
        ("src/x.py no_such_name", "are not in `src/x.py`"),
        ("src/gone.py entry_role", "no file at the filing pull request's head"),
        ("#5699", "not merged in the run's range"),
    ],
)
def test_a_cause_in_neither_form_is_refused(cause, said):
    got = check({"TD-1": entry("TD-1", cause)})
    assert got is not None and said in got and "TD-1" in got


def test_an_entry_the_filing_pull_request_does_not_add_is_refused():
    got = check({"TD-1": entry("TD-1", "#5700"), "TD-2": entry("TD-2", "#5700")}, added=["TD-1"])
    assert "TD-2: #7 does not add its file" in got
    got = check({"TD-1": entry("TD-1", "#5700")}, added=["TD-1", "TD-9"])
    assert "adds TD-9" in got


def test_a_merged_filing_pull_request_is_refused_naming_the_rule():
    got = check({"TD-1": entry("TD-1", "#5700", 1)}, state="MERGED")
    assert "end comes before the merge" in got and "only `other`" in got
    assert "not open" in check({"TD-1": entry("TD-1", "#5700", 1)}, state="CLOSED")


def test_the_coverage_entries_are_bounded_by_their_own_rules_not_the_limit():
    text = covered("TD-1", "coverage waivers", 16)
    assert check({"TD-1": text}) is None
    assert "cites `#5700`" in check({"TD-1": covered("TD-1", "coverage goal", 1, cite="#5700")})
    got = check({"TD-1": text, "TD-2": covered("TD-2", "coverage waivers", 1)})
    assert "one entry holds it" in got
    assert check({"TD-1": text, "TD-2": entry("TD-2")}) is None


def test_a_section_reads_the_first_item_on_the_headers_line_and_stops_at_a_blank():
    text = covered("TD-1", "#5700", 2)
    assert section(text, "Findings") == [
        "- src/x.py:1 — finding 0 (Cause: #5700)",
        "- src/x.py:2 — finding 1 (Cause: #5700)",
    ]
    assert section(text, "Cause") == ["#5700"] and section(text, "Why") is None


def test_the_ranges_merged_pull_requests_are_read_from_squash_subjects():
    assert stage_audit_filing.merged_in(["TD-1: a (#5700)", "queue: b (#12)", "no number"]) == {5700, 12}


def test_added_entries_are_the_ledgers_new_files_alone():
    files = ["docs/ledger/TD-1.md", "docs/ledger/TD-2.md", "docs/ledger/archive/TD-3.md", "src/x.py"]
    got = stage_audit_filing.added_entries(files, "docs/ledger", lambda f: f.endswith("TD-2.md"))
    assert got == ("TD-1",)


# -- the flow's key --------------------------------------------------------------------------------------------------


def wise() -> dict:
    return yaml.safe_load((flow3.PACKAGE_DIR / "design-wise" / flow3.FILE).read_text(encoding="utf-8"))


def test_the_built_in_design_wise_gives_its_three_audits_fifteen_findings_in_three_files():
    assert [(a["name"], flow3.batch_of(a)) for a in wise()["audits"]] == [
        ("Docs audit", CAP),
        ("Tests audit", CAP),
        ("Code audit", CAP),
        ("Waste audit", None),  # it files one list, never a batch
    ]
    got = flow3.check(wise())
    assert got.usable and not any("older form" in i for i in got.info)


def test_the_older_batch_reads_as_three_files_and_is_warned_of():
    doc = wise()
    doc["audits"][0]["batch"] = {"by": "cause", "max": 5}
    got = flow3.check(doc)
    assert got.usable and flow3.batch_of(doc["audits"][0]) == flow3.Batch(5, 3)
    assert [i for i in got.info if "older form" in i] == [
        "warning: Docs audit: `batch: {by: cause, max: 5}` is the older form, read as `{findings: 5, files: 3}`"
    ]


@pytest.mark.parametrize(
    "batch",
    [
        {"by": "cause"},
        {"by": "file", "max": 5},
        {"by": "cause", "max": 0},
        {"by": "cause", "max": True},
        {"findings": 0, "files": 3},
        {"findings": 15, "files": 0},
        {"findings": 15},
        {"files": 3},
        {"findings": 15, "files": 3, "kinds": 4},
        {"findings": 15, "files": 3, "by": "cause"},
        5,
    ],
)
def test_a_batch_in_neither_form_is_refused_by_rule_10(batch):
    doc = wise()
    doc["audits"][0]["batch"] = batch
    got = flow3.check(doc)
    assert not got.usable and any("`batch:`" in p and "rule 10" in p for p in got.problems)
    assert flow3.batch_of(doc["audits"][0]) is None


# -- the end ---------------------------------------------------------------------------------------------------------


def run(**over) -> dict:
    return {
        "started_at": START,
        "holder": ME,
        "base": "b" * 40,
        "read_from": "a" * 40,
        "offers": 1,
        "ended": None,
        **over,
    }


class Store:
    def __init__(self, record):
        self.record = record
        self.writes: list[dict] = []

    def locked(self):
        return threading.RLock()

    def audit(self, team, key):
        return copy.deepcopy(self.record)

    def put_audit(self, team, key, record, **_kw):
        self.record = copy.deepcopy(dict(record))
        self.writes.append(self.record)

    def audits(self):
        return {("core", "docs"): copy.deepcopy(self.record)}


def _end(store, reason, *, filing=None, cap=CAP, checked=(None, HEAD), outcome="findings-filed"):
    seen = []

    def check_filing(named, n, record, c, _mine):
        seen.append((list(named), n, c))
        return checked

    got = end_audit(
        store,
        REF,
        ME,
        outcome,
        reason,
        team="core",
        given=lambda: [{"id": t, "by": ME, "at": "2026-12-09T10:30:00Z"} for t in ("TD-12", "TD-13")],
        now=lambda: NOW,
        filing=filing,
        cap=lambda _t, _k: cap,
        check_filing=check_filing,
    )
    return got, seen


def test_under_batch_an_entry_named_without_filing_is_refused():
    store = Store(run())
    with pytest.raises(Refused, match="names its filing pull request"):
        _end(store, "TD-12")
    assert store.writes == []


def test_under_batch_filing_with_no_entry_named_is_refused():
    store = Store(run())
    with pytest.raises(Refused, match="goes with an entry named"):
        _end(store, "nothing to name", filing=7)
    assert store.writes == []


def test_filing_is_refused_with_no_batch_and_with_another_outcome():
    with pytest.raises(Refused, match="for an audit with `batch:`"):
        _end(Store(run()), "TD-12", filing=7, cap=None)
    with pytest.raises(Refused, match="`findings-filed` alone"):
        _end(Store(run()), "looked everywhere", filing=7, outcome="nothing-found")
    assert filing_refusal("findings-filed", ["TD-12"], None, None) is None  # no batch: files as before


def test_a_refused_filing_writes_nothing_and_names_the_fact():
    store = Store(run())
    with pytest.raises(Refused, match="TD-13: #7 does not add its file"):
        _end(store, "TD-12 TD-13", filing=7, checked=("TD-13: #7 does not add its file", HEAD))
    assert store.writes == []


def test_an_accepted_end_keeps_the_filing_marks_it_for_the_gate_and_hands_it_on_with_the_runs_read_from():
    store = Store(run(handed=[{"pr": 3, "read_from": "c" * 40}]))
    got, seen = _end(store, "filed TD-12 and TD-13", filing=7)
    assert got["went"] == "done" and seen == [(["TD-12", "TD-13"], 7, CAP)]
    rec = store.record
    assert (rec["filing"], rec["filing_head"]) == (7, HEAD)
    assert rec["filing_merge"] == {"since": "2026-12-09T12:00:00Z"}
    assert rec["handed"] == [{"pr": 3, "read_from": "c" * 40}, {"pr": 7, "read_from": "a" * 40}]
    assert rec["read_from"] == "b" * 40  # the run read its range: the next reads from its base (TD-3037)
    assert stage_audit.filing_merging(rec) == 7


def test_a_run_that_starts_while_the_gate_holds_the_filing_carries_the_mark():
    prior = stage_audit.finished(run(), "findings-filed", "TD-12", NOW, filing=7, filing_head=HEAD)
    fresh = stage_audit.started("next", "d" * 40, NOW, read_from="b" * 40, prior=prior)
    assert stage_audit.filing_merging(fresh) == 7 and fresh["filing_head"] == HEAD
    later = stage_audit.finished(fresh, "nothing-found", "looked", NOW)
    assert stage_audit.filing_merging(later) == 7  # an end with no filing leaves the gate's mark alone


# -- the gate's merge ------------------------------------------------------------------------------------------------


def merging(**over) -> dict:
    rec = stage_audit.finished(run(), "findings-filed", "TD-12", NOW, filing=7, filing_head=HEAD)
    return {**rec, **over}


def reach(*, gate=None, land=None, reread=lambda _n: HEAD, state=None):
    return stage_audit_pass.AuditReach(
        start=lambda *_a, **_k: None,
        claim=lambda *_a: None,
        end=lambda _h: None,
        head=lambda: None,
        merged_since=lambda *_a: None,
        pr_state=state,
        gate=gate,
        land=land,
        reread=reread,
    )


def test_an_accepted_filing_is_merged_by_the_gate_at_the_head_the_end_read():
    store = Store(merging())
    calls = []
    r = reach(
        gate=lambda n, h: calls.append(("gate", n, h)) or {"verdict": "pass", "failed": []},
        land=lambda n, h: calls.append(("land", n, h)) or None,
    )
    got = stage_audit_pass.land_filing(store, "core", "docs", store.record, r, NOW)
    assert calls == [("gate", 7, HEAD), ("land", 7, HEAD)]
    assert got["filing_gate"]["outcome"] == "merged" and stage_audit.filing_merging(store.record) is None


@pytest.mark.parametrize(
    ("gate", "land", "reread", "said"),
    [
        (lambda n, h: {"verdict": "fail", "failed": ["review"]}, None, lambda _n: HEAD, "failed on review"),
        (lambda n, h: {"verdict": "fail", "failed": ["reach"]}, None, lambda _n: HEAD, "failed on reach"),
        (None, None, lambda _n: "e" * 40, "not ffffffffffff"),
        (
            lambda n, h: {"verdict": "pass"},
            lambda n, h: "the pull request conflicts with main",
            lambda _n: HEAD,
            "conflicts",
        ),
    ],
)
def test_a_gate_that_refuses_for_any_cause_leaves_the_filing_to_the_unheld_seat(gate, land, reread, said):
    store = Store(merging())
    r = reach(
        gate=gate or (lambda n, h: pytest.fail("no gate on a moved head")),
        land=land or (lambda n, h: pytest.fail("no merge after a refusal")),
        reread=reread,
    )
    got = stage_audit_pass.land_filing(store, "core", "docs", store.record, r, NOW)
    assert got["filing_gate"]["outcome"] == "refused" and said in got["filing_gate"]["reason"]
    assert stage_audit.filing_merging(store.record) is None


def test_a_gate_with_no_reading_is_tried_again_for_an_hour_then_left_to_the_unheld_seat():
    store = Store(merging())
    r = reach(gate=lambda n, h: None, land=lambda n, h: None)
    assert stage_audit_pass.land_filing(store, "core", "docs", store.record, r, NOW + timedelta(minutes=30)) is None
    assert stage_audit.filing_merging(store.record) == 7 and store.writes == []
    got = stage_audit_pass.land_filing(store, "core", "docs", store.record, r, NOW + timedelta(hours=1))
    assert got["filing_gate"]["outcome"] == "unread"


def test_the_unheld_pull_request_trigger_skips_a_filing_the_gate_still_holds():
    order = {"pr": 7, "pr_order": True, "filing": True, "filing_since": "2026-12-09T08:00:00Z"}
    held = {n for a in Store(merging()).audits().values() if (n := stage_audit.filing_merging(a)) is not None}
    assert stage_job.pr_objects([order], {}, {}, work=held) == {}
    after = stage_audit.filing_ended(merging(), "refused", "the merge gate failed on review", NOW)
    held = {n for n in [stage_audit.filing_merging(after)] if n is not None}
    assert stage_job.pr_objects([order], {}, {}, work=held)["pr-7"].kind == "filing"


def test_an_open_handed_pull_request_is_read_at_most_once_every_few_minutes(monkeypatch):
    from shiftlead import stage_end

    reads = []

    class Facts:
        def __init__(self, _root):
            pass

        def pull_request(self, _branch, number):
            reads.append(number)
            return stage_end.PullRequest(number, HEAD, "b", "OPEN", False, True, ())

    monkeypatch.setattr(stage_end, "ForgeFacts", Facts)
    monkeypatch.setattr(stage_audit_pass, "_STATES", {})
    clock = [1000.0]
    monkeypatch.setattr(stage_audit_pass.time, "monotonic", lambda: clock[0])
    state = stage_audit_pass.pr_state("/repo")
    assert [state(7), state(7)] == ["OPEN", "OPEN"] and reads == [7]
    clock[0] += stage_audit_pass.STATE_EVERY
    assert state(7) == "OPEN" and reads == [7, 7]


# -- what a run is told ----------------------------------------------------------------------------------------------


def test_a_batched_audit_is_told_to_group_by_file_and_kind_and_end_with_its_filing_pull_request():
    audit = wise()["audits"][0]
    said = stage_audit_start.told(audit, team="core", base="c" * 40)
    assert "group the findings by file and kind" in said and "at most 15 findings in 3 different files" in said
    assert all(f"`{k}`" in said for k in stage_audit_filing.KINDS)
    assert "`**Group:**`" in said and "`**Findings:**`" in said and "Each finding names its own cause" in said
    assert "`behaviour` filed as another kind" in said
    assert "`findings-filed --filing <n>`" in said and "file each problem you find as an entry of its own" not in said
    plain = stage_audit_start.told({k: v for k, v in audit.items() if k != "batch"}, team="core", base="c" * 40)
    assert "file each problem you find as an entry of its own" in plain and "--filing" not in plain
    assert "group the findings by" not in plain


def test_another_logins_filing_pull_request_is_refused_naming_whose_it_is():
    said = "#7 is not the org's own: author m is not the home's"
    assert refusal(["TD-1"], Filing(7, "OPEN", HEAD, False, ("TD-1",), said), 7, 5, {}.get, {}.get, set) == said


class NoRecords:
    def entry(self, _tid):
        return None

    def entries(self):
        return {}


def test_a_filing_pull_request_that_also_changes_an_open_entry_is_accepted_at_the_end(tmp_path, monkeypatch):
    """TD-3703: the `code` brief adds what a run knows of an open entry (`ledger.py note`) in its filing pull request,
    which may change that entry's file though it adds none but those the end names."""
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    new, open_one = "docs/ledger/TD-1.md", "docs/ledger/TD-2.md"
    monkeypatch.setattr(stage_end, "_open_entries", lambda *_a: [])

    class Forge:
        def pull_request(self, _branch, number):
            return stage_end.PullRequest(number, HEAD, "b", "OPEN", False, True, (new, open_one))

        def text_at(self, path, ref):
            if ref == HEAD:
                return entry("TD-1") if path == new else CODE
            return "## TD-2: t\n" if path == open_one else None  # at the base

    got = stage_end._check_filing(Forge(), str(tmp_path), NoRecords(), ["TD-1"], 7, {}, CAP, {"TD-1"}, ())
    assert got == (None, HEAD)


def test_an_end_under_way_in_the_old_form_is_refused_with_the_new_form_named(tmp_path):
    """TD-4407: a run that started before this went live ends with `**Cause:**` entries: the home's check, not only
    its words, says what an entry is now."""

    class Forge:
        def pull_request(self, _branch, number):
            return stage_end.PullRequest(number, HEAD, "b", "OPEN", False, True, ("docs/ledger/TD-1.md",))

        def text_at(self, path, ref):
            old = f"## TD-1: t\n\n**Cause:** {CAUSE}\n\n**Findings:** {lines(1)[0]}\n"
            return (old if path.endswith(".md") else CODE) if ref == HEAD else None

    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    why, _head = stage_end._check_filing(Forge(), str(tmp_path), NoRecords(), ["TD-1"], 7, {}, CAP, {"TD-1"}, ())
    assert why is not None and "`**Group:**` line" in why
