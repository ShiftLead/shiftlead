"""Coverage finds the changed lines no test runs (design §4.9c *Coverage*, TD-3040): the flow check, the measure and
its `other`s, the figures from Cobertura and LCOV, and the end's check of uncovered lines, waivers and goals."""

from __future__ import annotations

import copy
import dataclasses
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from test_suite_slots import slot_tree  # noqa: F401, F811  (a fixture)

from shiftlead import coverage as cov
from shiftlead import flow3, stage_audit, stage_audit_end, stage_audit_measure, stage_end
from shiftlead.stage_audit import AuditReading, Clock
from shiftlead.stage_audit_end import end_audit
from shiftlead.stage_end import Refused

pytestmark = pytest.mark.unit

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
ME = "ao-audit-core-tests"
REF = "audit:core/tests"
BASE = "b" * 40
FROM = "a" * 40
CFG = {"tools": [{"name": "pytest", "paths": ["src/**"], "run": "make cov", "format": "cobertura"}]}


class Store:
    def __init__(self, record=None):
        self.record = record
        self.writes: list[dict] = []

    def locked(self):
        return threading.RLock()

    def audit(self, team, key):
        return copy.deepcopy(self.record)

    def put_audit(self, team, key, record):
        self.record = copy.deepcopy(dict(record))
        self.writes.append(self.record)


# the flow check, and a team on a node


def _flow(audit: dict) -> dict:
    return {"name": "x", "audits": [{"name": "Tests", "model": "sonnet", "every": "1 days", "brief": "tests", **audit}]}


def _problems(audit: dict) -> list[str]:
    stage = {"name": "Build", "does": "build", "model": "opus", "takes": "any", "work-pushed": "merge"}
    doc = {"format": 3, **_flow(audit), "stages": [stage]}
    return [p for p in flow3.check_text(yaml.safe_dump(doc)).problems if "Tests" in p]


def test_coverage_is_an_audit_key_and_is_refused_without_batch():
    assert "coverage" in flow3.AUDIT_KEYS
    assert any("stands only beside `batch:`" in p for p in _problems({"coverage": CFG}))
    assert not _problems({"coverage": CFG, "batch": {"by": "cause", "max": 5}})


@pytest.mark.parametrize(
    "raw, words",
    [
        ({"tools": []}, "list of tools"),
        ({"tools": [{**CFG["tools"][0], "format": "xml"}]}, "cobertura or lcov"),
        ({**CFG, "goal": {"changed": 120}}, "percent"),
        ({**CFG, "unlisted": "drop"}, "ignore or ask"),
        ({**CFG, "waive-max": -1}, "waive-max"),
        ({**CFG, "spare": 1}, "no key"),
        ({"tools": [{**CFG["tools"][0], "timeout": "soon"}]}, "timeout"),
    ],
)
def test_a_coverage_written_otherwise_is_refused(raw, words):
    assert words in (cov.problem(raw) or "")


def test_a_node_teams_flow_with_coverage_reads_not_followable():
    doc = _flow({"coverage": CFG, "batch": {"by": "cause", "max": 5}})
    got, known = flow3.node_reasons(doc, "package", Path("."), "core", "box2", lambda p: "")
    assert known and got == ["Tests measures coverage on the home's host, and core runs on box2"]
    assert flow3.coverage_on_node(_flow({}), "core", "box2") is None


# the reports, resolved


COBERTURA = """<?xml version="1.0" ?>
<coverage><sources><source>{tree}/src</source></sources><packages><package><classes>
<class filename="shiftlead/flow3.py"><lines><line number="1" hits="1"/><line number="2" hits="0"/>
<line number="3" hits="0"/><line number="4" hits="2"/></lines></class>
<class filename="shiftlead/other.py"><lines><line number="1" hits="1"/></lines></class>
<class filename="../../elsewhere/x.py"><lines><line number="1" hits="1"/></lines></class>
</classes></package></packages></coverage>"""

LCOV = """SF:{tree}/src/shiftlead/flow3.py
DA:1,1
DA:2,0
DA:3,0
DA:4,2
end_of_record
SF:src/shiftlead/other.py
DA:1,1
end_of_record
SF:/elsewhere/x.py
DA:1,1
end_of_record
"""

FILES = ["src/shiftlead/flow3.py", "src/shiftlead/other.py", "README.md"]
DIFF = """diff --git a/src/shiftlead/flow3.py b/src/shiftlead/flow3.py
--- a/src/shiftlead/flow3.py
+++ b/src/shiftlead/flow3.py
@@ -1,0 +2,3 @@
"""


def _figures(fmt: str, tree: str) -> dict:
    cfg = cov.config_of({"coverage": {"tools": [{**CFG["tools"][0], "format": fmt}], "unlisted": "ignore"}})
    assert cfg is not None
    changed = cov.changed_lines(DIFF)
    assigned = cov.assign(cfg, FILES, changed)
    text = (COBERTURA if fmt == "cobertura" else LCOV).format(tree=tree)
    roots, names = cov.cobertura(text) if fmt == "cobertura" else (None, cov.lcov(text))
    resolved, stray = cov.resolve(names, tree, assigned.by_tool["pytest"], roots)
    return {**cov.measured(cfg, assigned, {"pytest": resolved}, changed), "stray": stray}


def test_cobertura_with_cov_src_names_and_lcov_with_absolute_sfs_give_the_same_figures(tmp_path):
    a, b = _figures("cobertura", str(tmp_path)), _figures("lcov", str(tmp_path))
    for k in ("figures", "uncovered", "below"):
        assert a[k] == b[k]
    assert a["uncovered"] == {"src/shiftlead/flow3.py": [2, 3]}
    assert a["figures"] == {"changed": round(100 / 3, 2), "whole": 60.0}


def test_a_name_outside_the_tree_is_counted_unresolved(tmp_path):
    assert _figures("cobertura", str(tmp_path))["stray"] == ["../../elsewhere/x.py"]
    assert _figures("lcov", str(tmp_path))["stray"] == ["/elsewhere/x.py"]


def test_ignore_drops_a_file_from_both_figures():
    cfg = cov.config_of({"coverage": {**CFG, "ignore": ["src/shiftlead/other.py"]}})
    assert cfg is not None
    changed = {"src/shiftlead/flow3.py": {2}, "src/shiftlead/other.py": {1}}
    assigned = cov.assign(cfg, FILES[:2], changed)
    assert assigned.ignored == 1 and assigned.by_tool["pytest"] == ("src/shiftlead/flow3.py",)
    got = cov.measured(cfg, assigned, {"pytest": {"src/shiftlead/flow3.py": {1: 1, 2: 1}}}, changed)
    assert got["figures"] == {"changed": 100.0, "whole": 100.0}


def test_a_changed_file_its_report_does_not_list_is_uncovered_whole_and_a_bare_path_covers_it():
    cfg = cov.config_of({"coverage": CFG})
    assert cfg is not None
    changed = {"src/shiftlead/new.py": {1, 2, 3}}
    assigned = cov.assign(cfg, ["src/shiftlead/new.py", "src/shiftlead/flow3.py"], changed)
    got = cov.measured(cfg, assigned, {"pytest": {"src/shiftlead/flow3.py": {1: 1}}}, changed)
    assert got["uncovered"] == {"src/shiftlead/new.py": [1, 2, 3]}
    assert got["unlisted_files"] == ["src/shiftlead/new.py"]
    assert got["figures"] == {"changed": 0.0, "whole": 25.0}
    assert cov.end_problem(got, ["src/shiftlead/new.py"], [], 0, []) is None


def test_a_goal_over_no_lines_is_met():
    cfg = cov.config_of({"coverage": {**CFG, "goal": {"changed": 90, "whole": 10}}})
    assert cfg is not None
    assigned = cov.assign(cfg, ["src/shiftlead/flow3.py"], {})
    got = cov.measured(cfg, assigned, {"pytest": {"src/shiftlead/flow3.py": {1: 1}}}, {})
    assert got["figures"]["changed"] is None and got["below"] == []


def test_an_uncovered_line_in_no_finding_or_only_under_a_listed_files_bare_path_refuses():
    result = {"uncovered": {"src/a.py": [4, 5]}, "unlisted_files": [], "below": []}
    assert "src/a.py:4" in (cov.end_problem(result, [], [], 0, []) or "")
    assert "src/a.py:4" in (cov.end_problem(result, ["src/a.py"], [], 0, []) or "")
    assert "src/a.py:5" in (cov.end_problem(result, ["src/a.py:4"], [], 0, []) or "")
    assert cov.end_problem(result, ["src/a.py:3-5"], [], 0, []) is None


def test_a_line_moved_since_an_open_entry_was_written_is_uncovered():
    result = {"uncovered": {"src/a.py": [14]}, "unlisted_files": [], "below": []}
    assert "src/a.py:14" in (cov.end_problem(result, ["src/a.py:10-12"], [], 0, []) or "")


def test_waivers_cover_uncovered_lines_alone_with_a_reason_and_under_the_cap():
    result = {"uncovered": {"src/a.py": [4, 5, 6]}, "unlisted_files": [], "below": []}
    waived, bad = cov.waivers("src/a.py:4-5 — only the live forge reaches it\n")
    assert bad is None and waived == [("src/a.py", 4, 5, "only the live forge reaches it")]
    assert "past `waive-max`" in (cov.end_problem(result, ["src/a.py:6"], waived, 1, []) or "")
    assert cov.end_problem(result, ["src/a.py:6"], waived, 2, []) is None
    stray, _ = cov.waivers("src/a.py:7 — nope")
    assert "no uncovered changed line" in (cov.end_problem(result, ["src/a.py:4-6"], stray, 5, []) or "")
    assert cov.waivers("src/a.py — no line")[1]


def test_a_goal_below_needs_its_coverage_goal_line():
    result = {"uncovered": {}, "below": [{"where": "coverage", "figure": "changed", "got": 50.0, "goal": 80.0}]}
    assert "below its goal" in (cov.end_problem(result, [], [], 0, []) or "")
    assert cov.end_problem(result, [], [], 0, ["coverage"]) is None


# the measure


class Slot:
    released = 0

    def env(self):
        return {"CADENCE_SUITE_SLOT": "0:1:2"}

    def release(self):
        Slot.released += 1


def test_a_measure_tells_its_slot_how_its_tools_ended(tmp_path):
    """TD-3589 (design §6 *Suites at once*, *How a run ended*): *passed* with figures, *failed* without, told before
    the slot is freed."""
    for how, over in (("passed", {"report": COBERTURA}), ("failed", {"fails": "pytest's command failed"})):
        said: list[str] = []

        class Told(Slot):
            def ended(self, how, said=said):
                said.append(how)

            def release(self, said=said):
                said.append("released")

        store = Store(_queued())
        at = tmp_path / how
        reach = dataclasses.replace(_reach(at, **over), take_slot=lambda what, cls=Told: cls())
        stage_audit_measure.measure(store, "core", "tests", _cfg(), store.record, reach, home=at, now=lambda: NOW)
        assert said == [how, "released"]


def _queued(**over) -> dict:
    return {**stage_audit.queued(BASE, NOW, "agent-1", read_from=FROM), **over}


def _reach(tmp_path, *, report=None, fails=None, files=FILES, diff=DIFF, ended=None, envs=None):
    ended = [] if ended is None else ended
    envs = [] if envs is None else envs

    def run_tool(tool, tree, out, env):
        envs.append(dict(env))
        if fails:
            raise cov.Unanswered(fails)
        if report is not None:
            out.write_text(report.format(tree=tree), encoding="utf-8")

    return stage_audit_measure.MeasureReach(
        take_slot=lambda what: Slot(),
        files_at=lambda base: list(files),
        diff=lambda a, b: diff,
        checkout=lambda tree, base: tree.mkdir(parents=True, exist_ok=True),
        run_tool=run_tool,
        other=lambda run, reason: ended.append(reason),
    )


def _cfg(**over):
    got = cov.config_of({"coverage": {**CFG, "unlisted": "ignore", **over}})
    assert got is not None
    return got


def test_the_measure_runs_its_tools_in_a_slot_and_writes_its_figures_and_result(tmp_path):
    store = Store(_queued())
    Slot.released = 0
    got = stage_audit_measure.measure(
        store, "core", "tests", _cfg(), store.record, _reach(tmp_path, report=COBERTURA), home=tmp_path, now=lambda: NOW
    )
    assert got is not None and got["measure"] == "done" and Slot.released == 1
    assert [w["measure"] for w in store.writes] == ["running", "done"] and store.writes[0]["slot_at"]
    assert got["coverage"]["uncovered_lines"] == 2 and got["coverage"]["unresolved"] == 1
    result = json.loads(Path(got["coverage"]["result"]).read_text())
    assert result["uncovered"] == {"src/shiftlead/flow3.py": [2, 3]}
    assert Path(got["coverage"]["result"]).parent == tmp_path / "audits" / "core" / "tests"


@pytest.mark.parametrize(
    "kw, words",
    [
        ({"fails": "pytest's command failed (exit 2: boom)"}, "command failed"),
        ({"fails": "pytest outlasted its timeout of 30 minutes"}, "outlasted"),
        ({"report": "<coverage"}, "does not parse"),
        ({"report": "<coverage/>"}, "lists no lines"),
        ({"report": '<coverage><class filename="/x/y.py"><line number="1" hits="1"/></class></coverage>'}, "resolves"),
        ({}, "wrote no report"),
    ],
)
def test_each_tool_that_cannot_answer_ends_the_run_other_before_any_session(tmp_path, kw, words):
    store, ended = Store(_queued()), []
    got = stage_audit_measure.measure(
        store, "core", "tests", _cfg(), store.record, _reach(tmp_path, ended=ended, **kw), home=tmp_path
    )
    assert got is None and len(ended) == 1 and words in ended[0]


def test_a_file_two_tools_match_and_a_changed_file_no_tool_takes_under_ask_end_other(tmp_path):
    two = cov.config_of(
        {"coverage": {"tools": [*CFG["tools"], {**CFG["tools"][0], "name": "again"}], "unlisted": "ignore"}}
    )
    store, ended = Store(_queued()), []
    stage_audit_measure.measure(store, "core", "tests", two, store.record, _reach(tmp_path, ended=ended), home=tmp_path)
    assert "two tools" in ended[0]
    ask = cov.config_of({"coverage": CFG})
    store, ended = Store(_queued()), []
    readme = "diff --git a/README.md b/README.md\n+++ b/README.md\n@@ -1,0 +1,1 @@\n"
    stage_audit_measure.measure(
        store, "core", "tests", ask, store.record, _reach(tmp_path, ended=ended, diff=readme), home=tmp_path
    )
    assert "README.md matches no tool" in ended[0]


def test_a_measure_begun_again_meanwhile_is_not_written(tmp_path):
    store = Store(_queued(measure_by="agent-2"))
    got = stage_audit_measure.measure(
        store, "core", "tests", _cfg(), _queued(), _reach(tmp_path, report=COBERTURA), home=tmp_path
    )
    assert got is None and store.writes == []


# the acts on a measured run


def _reading(**over) -> AuditReading:
    return AuditReading(may_start=True, measures=True, agent_start="agent-1", measure_bound=1800.0, **over)


def test_a_start_under_coverage_measures_first_and_a_measured_run_starts_its_session():
    day = Clock(1, "days")
    assert stage_audit.choose(None, day, _reading(), NOW).name == "measure"
    done = {**_queued(), "measure": "done", "coverage": {"figures": {}}}
    assert stage_audit.choose(done, day, _reading(), NOW).name == "start-session"
    assert stage_audit.choose(_queued(), day, _reading(), NOW) is None
    rec = stage_audit.queued(BASE, NOW, "agent-1")
    assert rec["holder"] is None and rec["measure"] == "queued" and rec["measure_by"] == "agent-1"


def test_a_queued_measure_past_an_hour_and_one_from_an_earlier_agent_start_are_begun_again():
    day = Clock(1, "days")
    late = NOW + timedelta(minutes=61)
    assert stage_audit.choose(_queued(), day, _reading(), late).name == "measure-again"
    for state in ("queued", "running"):
        old = _queued(measure=state, measure_by="agent-0", slot_at="2026-12-09T12:00:00Z")
        assert stage_audit.choose(old, day, _reading(), NOW).case == "restart"


def test_a_running_measure_is_stale_past_its_timeouts_and_ten_minutes():
    day = Clock(1, "days")
    running = _queued(measure="running", slot_at="2026-12-09T12:00:00Z")
    assert stage_audit.choose(running, day, _reading(), NOW + timedelta(minutes=39)) is None
    assert stage_audit.choose(running, day, _reading(), NOW + timedelta(minutes=40)).name == "measure-stale"


def test_a_measure_begun_again_writes_main_head_and_tells_nobody():
    from shiftlead import stage_audit_pass as sap

    store, began, lines = Store(_queued(measure_by="agent-0")), [], []
    reach = sap.AuditReach(
        start=lambda *a, **k: None,
        claim=lambda h, r: None,
        end=lambda h: None,
        head=lambda: "c" * 40,
        merged_since=lambda *a: 0,
        measure=lambda team, key, audit, record: began.append(record),
        other=lambda *a: lines.append(a),
    )
    f = sap.AuditFacts(now=NOW, started=("core",), may_start=True, agent_start="agent-1")
    audit = {"name": "tests", "every": "1 days", "coverage": CFG}
    step = sap.step(store, "core", audit, f, reach)
    assert step.act is not None and step.act.name == "measure-again" and step.made and step.made.made
    assert store.record["base"] == "c" * 40 and store.record["measure_by"] == "agent-1"
    assert store.record["read_from"] == FROM and len(began) == 1 and lines == []


# the end


def _measured_run(tmp_path, uncovered, below=(), unlisted=()):
    result = tmp_path / "coverage.json"
    result.write_text(json.dumps({"uncovered": uncovered, "unlisted_files": list(unlisted), "below": list(below)}))
    return {
        "started_at": "2026-12-09T10:00:00Z",
        "holder": ME,
        "base": BASE,
        "read_from": FROM,
        "offers": 1,
        "ended": None,
        "measure": "done",
        "coverage": {"result": str(result)},
    }


def _end(store, outcome, reason="looked", *, wheres=(), goals=(), body="", waive=None, waive_max=0, filed=()):
    return end_audit(
        store,
        REF,
        ME,
        outcome,
        reason,
        team="core",
        given=lambda: [{"id": t, "by": ME, "at": "2026-12-09T10:30:00Z"} for t in filed],
        line=lambda text: "1a2b3c4d",
        now=lambda: NOW,
        waive=waive,
        coverage_of=lambda team, key: (True, waive_max),
        read_findings=lambda named, n, head: (list(wheres), set(goals), body),
        cap=lambda team, key: 5,
        filing=7 if filed else None,
        check_filing=lambda named, n, run, cap: (None, "f" * 40),
    )


def test_nothing_found_is_accepted_while_an_open_entrys_range_holds_every_uncovered_line(tmp_path):
    store = Store(_measured_run(tmp_path, {"src/a.py": [4, 5]}))
    got = _end(store, "nothing-found", wheres=["src/a.py:3-6"])
    assert got["went"] == "done" and store.record["ended"]["outcome"] == "nothing-found"


def test_an_uncovered_line_in_no_finding_refuses_the_end(tmp_path):
    store = Store(_measured_run(tmp_path, {"src/a.py": [4, 5]}))
    with pytest.raises(Refused, match="src/a.py:5"):
        _end(store, "nothing-found", wheres=["src/a.py:4"])
    assert store.writes == []


def test_an_open_coverage_goal_entry_satisfies_a_goal_below(tmp_path):
    below = [{"where": "pytest", "figure": "whole", "got": 40.0, "goal": 60.0}]
    store = Store(_measured_run(tmp_path, {}, below))
    with pytest.raises(Refused, match="below its goal"):
        _end(store, "nothing-found")
    assert _end(store, "nothing-found", goals=["pytest"])["went"] == "done"


@pytest.mark.parametrize("outcome", ["nothing-found", "other"])
def test_waive_with_any_end_but_findings_filed_is_refused(tmp_path, outcome):
    store = Store(_measured_run(tmp_path, {"src/a.py": [4]}))
    with pytest.raises(Refused, match="`--waive` goes with `findings-filed` alone"):
        _end(store, outcome, waive="src/a.py:4 — live only", waive_max=1)
    assert store.writes == []


def test_waivers_over_the_cap_refuse_and_under_it_are_kept_on_the_record(tmp_path):
    store = Store(_measured_run(tmp_path, {"src/a.py": [4, 5]}))
    body = "Waived:\n- src/a.py:4-5 — live only\n"
    with pytest.raises(Refused, match="past `waive-max`"):
        _end(store, "findings-filed", "TD-9", waive="src/a.py:4-5 — live only", waive_max=1, body=body, filed=["TD-9"])
    with pytest.raises(Refused, match="`Waived:`"):
        _end(store, "findings-filed", "TD-9", waive="src/a.py:4-5 — live only", waive_max=2, filed=["TD-9"])
    _end(store, "findings-filed", "TD-9", waive="src/a.py:4-5 — live only", waive_max=2, body=body, filed=["TD-9"])
    assert store.record["waived"] == ["src/a.py:4-5 — live only"]


def test_a_second_other_of_the_same_reason_writes_no_second_line_and_another_reason_replaces_it():
    lines, closed = [], []
    run = {"started_at": "2026-12-09T10:00:00Z", "base": BASE}

    def line(text):
        lines.append(text)
        return f"line{len(lines)}"

    first = stage_audit_end.other_line("core", "tests", run, "pytest failed", line, lambda i: True, None)
    assert first == {"person_reason": "pytest failed", "repeats": 0, "person_line": "line1"}
    again = stage_audit_end.other_line("core", "tests", {**run, **first}, "pytest failed", line, lambda i: True, None)
    assert again == {"repeats": 1} and len(lines) == 1
    other = stage_audit_end.other_line(
        "core", "tests", {**run, **first, **again}, "lcov failed", line, lambda i: True, lambda i, w: closed.append(i)
    )
    assert other == {"person_reason": "lcov failed", "repeats": 0, "person_line": "line2"} and closed == ["line1"]
    gone = stage_audit_end.other_line("core", "tests", {**run, **first}, "pytest failed", line, lambda i: False, None)
    assert gone["person_line"] == "line3"


def test_the_line_fields_ride_the_next_start_and_an_end_other_keeps_them(tmp_path):
    prior = {"started_at": "x", "person_line": "line1", "person_reason": "r", "repeats": 2, "ended": {}}
    assert stage_audit.started("h", BASE, NOW, prior=prior)["repeats"] == 2
    store = Store({**stage_audit.queued(BASE, NOW, "agent-1", prior=prior), "measure": "running"})
    got = stage_audit_end.end_other(
        store, "core", "tests", store.record, "r", line=lambda t: "new", line_open=lambda i: True, now=lambda: NOW
    )
    assert got is not None and got["repeats"] == 3 and got["person_line"] == "line1"
    assert got["ended"]["outcome"] == "other" and not stage_audit.measuring(got)


def test_read_findings_reads_open_entries_and_a_filing_jobs_pull_request(monkeypatch, tmp_path):
    entry = (
        "## TD-5: x\n\n**Priority:** Medium\n\n**Cause:** coverage goal\n\n"
        "**Findings:** - pytest — whole 40% below 60% (Cause: coverage goal)\n"
    )
    filed = "## TD-6: y\n\n**Cause:** #12\n\n**Findings:** - src/a.py:4-5 — no test (Cause: #12)\n"
    monkeypatch.setattr(stage_end, "_open_entries", lambda root, d: [entry])
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    (tmp_path / "docs" / "ledger" / "README.md").write_text("# Ledger\n")

    class PR:
        number, head, base, state, files = 9, "h" * 40, "main", "OPEN", ("docs/ledger/TD-6.md",)

    class Facts:
        def pull_request(self, branch, number):
            return PR()

        def text_at(self, path, ref):
            return filed if ref == PR.head and path.endswith("TD-6.md") else None

    class Jobs:
        def jobs(self):
            return {"pr-9": {"kind": "filing", "object": "9", "closed_at": None}}

    wheres, goals, body = stage_end._read_findings(Facts(), str(tmp_path), Jobs(), [], None, None)
    assert "src/a.py:4-5" in wheres and goals == {"pytest"} and body is None


def _git(*args, cwd):
    import subprocess

    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def test_open_entries_reads_every_entry_at_the_head_of_a_real_repo(tmp_path):
    """Git gives each object's size in bytes: an entry holding an em dash must not swallow the next one."""
    ledger_dir = tmp_path / "docs" / "ledger"
    (ledger_dir / "archive").mkdir(parents=True)
    first = "## TD-5: x\n\n**Findings:** - src/a.py:4-5 — no test (Cause: #12)\n"
    second = "## TD-6: y\n\n**Cause:** coverage goal\n"
    (ledger_dir / "TD-5.md").write_text(first, encoding="utf-8")
    (ledger_dir / "TD-6.md").write_text(second, encoding="utf-8")
    (ledger_dir / "README.md").write_text("# Ledger\n")
    (ledger_dir / "archive" / "TD-4.md").write_text("## TD-4: closed\n")
    _git("init", "-q", "-b", "main", cwd=tmp_path)
    _git("add", "-A", cwd=tmp_path)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", cwd=tmp_path)
    _git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=tmp_path)
    assert stage_end._open_entries(str(tmp_path), "docs/ledger") == [first, second]


def test_open_entries_refuses_where_git_cannot_list_the_ledger(tmp_path):
    _git("init", "-q", "-b", "main", cwd=tmp_path)  # no origin/main: ls-tree fails
    with pytest.raises(Refused, match="try again"):
        stage_end._open_entries(str(tmp_path), "docs/ledger")


def test_an_added_line_that_prints_as_a_header_keeps_its_files_later_hunks():
    """Under -U0 an added line whose text begins `++ ` prints `+++ …`: it is a header only before the first hunk."""
    diff = (
        "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n"
        "@@ -1,0 +2 @@\n+++ x\n@@ -5,0 +7,2 @@\n+y\n+z\n"
        "diff --git a/src/b.py b/src/b.py\nnew file mode 100644\n--- /dev/null\n+++ b/src/b.py\n@@ -0,0 +1 @@\n+w\n"
    )
    assert cov.changed_lines(diff) == {"src/a.py": {2, 7, 8}, "src/b.py": {1}}


def test_the_measure_hands_each_tool_the_held_slots_env(tmp_path):
    """A suite the tool starts is nested in the measure's slot, never waiting for a second one (§6 *Suites at once*)."""
    store, envs = Store(_queued()), []
    stage_audit_measure.measure(
        store, "core", "tests", _cfg(), store.record, _reach(tmp_path, report=COBERTURA, envs=envs), home=tmp_path
    )
    assert envs == [{"CADENCE_SUITE_SLOT": "0:1:2"}]


# the measure against the world: a real repo, a real tool, a real slot


def _repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src" / "shiftlead").mkdir(parents=True)
    (repo / ".gitignore").write_text(".venv/\n")
    (repo / "src" / "shiftlead" / "flow3.py").write_text("a = 1\n")
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("add", "-A", cwd=repo)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one", cwd=repo)
    first = _rev(repo)
    (repo / "src" / "shiftlead" / "flow3.py").write_text("a = 1\nb = 2\nc = 3\nd = 4\n")
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "two", cwd=repo)
    return repo, first, _rev(repo)


def _rev(repo):
    import subprocess

    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _real_reach(repo, ended):
    return stage_audit_measure.MeasureReach(
        take_slot=stage_audit_measure.slot_taker(Path(__file__).parent.parent),
        files_at=stage_audit_measure.files_at(repo),
        diff=stage_audit_measure.diff(repo),
        checkout=stage_audit_measure.checkout(repo),
        run_tool=stage_audit_measure.run_tool,
        other=lambda run, reason: ended.append(reason),
    )


def test_a_real_measure_takes_a_slot_its_tool_runs_nested_in_and_frees_it(tmp_path, slot_tree):  # noqa: F811
    import sys

    repo, first, second = _repo(tmp_path)
    seen = tmp_path / "nested.txt"
    script = (
        f"import sys; sys.path.insert(0, {str(Path(slot_tree['mod'].__file__).parent)!r}); import suite_slot; "
        f"open({str(seen)!r}, 'w').write(str(suite_slot.nested()))"
    )
    report = COBERTURA.replace("{tree}/src", "src")
    (tmp_path / "report.xml").write_text(report)
    run = f'{sys.executable} -c "{script}" && cp {tmp_path / "report.xml"} "$SHIFTLEAD_COVERAGE_REPORT"'
    cfg = cov.config_of({"coverage": {**CFG, "tools": [{**CFG["tools"][0], "run": run}], "unlisted": "ignore"}})
    store, ended = Store(stage_audit.queued(second, NOW, "agent-1", read_from=first)), []
    got = stage_audit_measure.measure(
        store, "core", "tests", cfg, store.record, _real_reach(repo, ended), home=tmp_path
    )
    assert ended == [] and got is not None and got["measure"] == "done"
    assert seen.read_text() == "True"  # the tool's suite saw itself inside the measure's slot
    assert slot_tree["mod"].holders(slot_tree["dir"]) == []  # freed once the measure ended
    result = json.loads(Path(got["coverage"]["result"]).read_text())
    assert result["uncovered"] == {"src/shiftlead/flow3.py": [2, 3]}
    tree = tmp_path / "audits" / "core" / "tests" / "tree"
    assert (tree / "src" / "shiftlead" / "flow3.py").read_text() == "a = 1\nb = 2\nc = 3\nd = 4\n"


def test_a_measures_slot_is_taken_marked_unattended(slot_tree):  # noqa: F811
    """TD-3477 (§6 *Suites at once*): nobody waits on an audit's measure, so its take is marked unattended and waits
    behind a person's run, whatever the home's own environment says."""
    slot = stage_audit_measure.slot_taker(Path(__file__).parent.parent)("audit tests")
    try:
        assert slot is not None
        rec = json.loads((slot_tree["dir"] / f"slot-{slot.n}").read_text())
        assert (rec["what"], rec["unattended"]) == ("audit tests", True)
    finally:
        slot.release()


def test_a_measure_on_a_pin_whose_take_has_no_unattended_still_takes_its_slot(slot_tree):  # noqa: F811
    """TD-3477: a pin older than agent-cadence's TD-328 has a `take()` with no `unattended`; the measure takes its slot
    there as before, rather than run uncounted on a refused argument."""
    path = Path(slot_tree["mod"].__file__)
    path.chmod(0o644)  # copied from the read-only cache
    path.write_text(
        "def take(what, repo='', sid=None, say=None, sleep=None):\n    return {'what': what, 'repo': repo}\n"
    )
    got = stage_audit_measure.slot_taker(Path(__file__).parent.parent)("audit tests")
    assert got is not None and got["what"] == "audit tests"


def test_the_real_checkout_moves_its_tree_to_the_base_and_keeps_ignored_files(tmp_path):
    repo, first, second = _repo(tmp_path)
    tree = tmp_path / "tree"
    check = stage_audit_measure.checkout(repo)
    check(tree, second)
    (tree / ".venv").mkdir()
    (tree / ".venv" / "kept").write_text("x")
    (tree / "stray.txt").write_text("x")
    (tree / "src" / "shiftlead" / "flow3.py").write_text("changed\n")
    check(tree, first)
    assert (tree / "src" / "shiftlead" / "flow3.py").read_text() == "a = 1\n"
    assert (tree / ".venv" / "kept").exists() and not (tree / "stray.txt").exists()
    assert stage_audit_measure.files_at(repo)(first) == [".gitignore", "src/shiftlead/flow3.py"]
    assert cov.changed_lines(stage_audit_measure.diff(repo)(first, second)) == {"src/shiftlead/flow3.py": {2, 3, 4}}
    with pytest.raises(cov.Unanswered, match="could not be checked out"):
        check(tmp_path / "other", "0" * 40)


def test_the_real_run_tool_says_a_failed_commands_exit_and_last_line(tmp_path):
    tool = cov.Tool("pytest", ("src/**",), "echo first >&2; echo boom >&2; exit 3", "cobertura")
    with pytest.raises(cov.Unanswered, match=r"pytest's command failed \(exit 3: boom\)"):
        stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {})


def test_a_failed_tools_output_is_kept_beside_its_report_and_named_in_the_reason(tmp_path):
    """TD-3203: pytest prints an INTERNALERROR on stdout, which was sent nowhere, and its last stderr line said
    nothing."""
    kept = tmp_path / "r.output"
    tool = cov.Tool("pytest", ("src/**",), "echo INTERNALERROR the cause; echo resolving >&2; exit 3", "cobertura")
    with pytest.raises(cov.Unanswered) as e:
        stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {})
    assert str(e.value) == f"pytest's command failed (exit 3: resolving); its output is in {kept}"
    assert kept.read_text() == "== stdout ==\nINTERNALERROR the cause\n\n== stderr ==\nresolving\n"
    assert sorted(f.name for f in tmp_path.iterdir()) == ["r.output"]
    fine = cov.Tool("pytest", ("src/**",), "echo fine", "cobertura")
    stage_audit_measure.run_tool(fine, tmp_path, tmp_path / "r", {})
    assert kept.read_text() == "== stdout ==\nfine\n\n== stderr ==\n"  # replaced each run


def test_a_tools_kept_output_is_the_tail_of_each_stream(tmp_path, monkeypatch):
    monkeypatch.setattr(stage_audit_measure, "OUTPUT_KEEP", 40)
    run = "for i in $(seq 1 30); do echo line$i; echo err$i >&2; done; exit 1"
    with pytest.raises(cov.Unanswered, match=r"\(exit 1: err30\); its output is in"):
        stage_audit_measure.run_tool(cov.Tool("pytest", ("src/**",), run, "lcov"), tmp_path, tmp_path / "r", {})
    out, _, err = (tmp_path / "r.output").read_text().partition("== stderr ==\n")
    assert out.startswith("== stdout ==\n[... the first ") and out.rstrip().endswith("line30")
    assert "line1\n" not in out and err.startswith("[... the first ") and err.endswith("err30\n")
    assert len(out) < 200 and len(err) < 100


def _audit_command(flow_file: str) -> str:
    """The tests audit's coverage command as `flow_file` gives it."""
    doc = yaml.safe_load((REPO / flow_file).read_text())
    if flow_file == ".shiftlead.yml":
        audit = doc["flows"]["design-wise"]["audits"]["tests-audit"]
    else:
        audit = next(a for a in doc["audits"] if a["name"] == "Tests audit")
    return audit["coverage"]["tools"][0]["run"]


REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("flow_file", [".shiftlead.yml", ".shiftlead/flows/design-wise-shiftlead/flow.yml"])
def test_the_tests_audits_report_step_writes_its_report_where_the_home_names_it_under_the_runners_home(
    tmp_path, monkeypatch, flow_file
):
    """TD-3203: the home names the report under `~/.shiftlead/audits/`, and the suite refuses every write a pytest
    process makes under the runner's home (TD-2446); the command's own pytest, on one test, with a scratch `HOME` the
    suite takes for the runner's, writes its report there all the same. The sync is left out: the suite's own venv
    runs it."""
    import sys

    run = _audit_command(flow_file)
    for part in (
        'pdm use -q "$(PATH=/usr/local/bin:/usr/bin:/bin command -v python3)" && ',
        'TMPDIR="$T" pdm sync -q -G ui -G dev && ',
    ):
        assert run.count(part) == 1, part
        run = run.replace(part, "")
    one = "tests/test_audit_coverage.py::test_a_goal_over_no_lines_is_met"
    for old, new in (("pdm run pytest", f'"{sys.executable}" -m pytest {one}'), ("-n 8", "-n 2")):
        assert run.count(old) == 1, old
        run = run.replace(old, new)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SHIFTLEAD_TEST_REAL_HOME", str(home))
    at = stage_audit_measure.place("ao-grind", "tests-audit", home / ".shiftlead")
    at.mkdir(parents=True)
    report = at / "python.report"
    stage_audit_measure.run_tool(cov.Tool("python", ("src/**/*.py",), run, "cobertura"), REPO, report, {})
    roots, names = cov.cobertura(report.read_text())
    assert any(names.values()) and "shiftlead/coverage.py" in names


def test_the_real_run_tool_kills_the_whole_group_past_its_timeout(tmp_path):
    import os
    import time

    pid_file = tmp_path / "pid"
    tool = cov.Tool("pytest", ("src/**",), f"sleep 60 & echo $! > {pid_file}; wait", "cobertura", timeout=1)
    with pytest.raises(cov.Unanswered, match="outlasted its timeout"):
        stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {})
    child = int(pid_file.read_text())
    for _ in range(50):  # the kill is sent; the child's reaping by init can lag a moment
        try:
            os.kill(child, 0)
            with open(f"/proc/{child}/stat") as f:
                if f.read().split(") ")[1].startswith("Z"):
                    break
        except (ProcessLookupError, FileNotFoundError):  # reaped, before the signal or between it and the read
            break
        time.sleep(0.1)
    else:
        pytest.fail("the tool's child outlived its group's kill")


def test_the_real_run_tool_starts_in_a_scope_of_its_own_with_its_report_and_slot(tmp_path, monkeypatch):
    """The tool's memory counts against its own limit, not the host agent's (TD-3201)."""
    asked, out = [], tmp_path / "env"

    def command(argv, env, memory):
        asked.append((argv, memory))
        return ["/bin/sh", "-c", 'IN_SCOPE=1 exec "$@"', "scope", *argv], env

    monkeypatch.setattr(stage_audit_measure.ownscope, "command", command)
    run = f'echo "$IN_SCOPE $SHIFTLEAD_COVERAGE_REPORT $CADENCE_SUITE_SLOT" > {out}'
    tool = cov.Tool("pytest", ("src/**",), run, "lcov")
    stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {"CADENCE_SUITE_SLOT": "1:2:3"})
    assert asked == [(["/bin/sh", "-c", run], stage_audit_measure.MEMORY)]
    assert out.read_text().split() == ["1", str(tmp_path / "r"), "1:2:3"]


def test_the_real_run_tool_past_its_timeout_kills_the_tools_scope(tmp_path, monkeypatch):
    killed = []
    monkeypatch.setattr(stage_audit_measure.ownscope, "kill", lambda pid: killed.append(pid))
    tool = cov.Tool("pytest", ("src/**",), f"echo $$ > {tmp_path / 'pid'}; sleep 60", "cobertura", timeout=1)
    with pytest.raises(cov.Unanswered, match="outlasted its timeout"):
        stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {})
    assert killed == [int((tmp_path / "pid").read_text())]


def test_the_real_run_tool_gives_the_tool_its_report_and_the_slot(tmp_path):
    out = tmp_path / "env"
    tool = cov.Tool("pytest", ("src/**",), f'echo "$SHIFTLEAD_COVERAGE_REPORT $CADENCE_SUITE_SLOT" > {out}', "lcov")
    stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {"CADENCE_SUITE_SLOT": "1:2:3"})
    assert out.read_text().split() == [str(tmp_path / "r"), "1:2:3"]


# a tool an earlier host agent left running (TD-3202)


def _running(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _until(says, what):
    import time

    end = time.monotonic() + 20
    while not says():
        assert time.monotonic() < end, what
        time.sleep(0.05)


@pytest.fixture
def earlier(tmp_path):
    """A tool started as an earlier host agent started it, by `run_tool` in a process since killed alone: the audit's
    directory, the tool's pid and its child's."""
    import os
    import signal
    import subprocess
    import sys

    at = tmp_path / "audits" / "core" / "tests"
    (at / "tree").mkdir(parents=True)
    pids = tmp_path / "pids"
    run = f"sleep 60 & echo $$ $! > {pids}.t; mv {pids}.t {pids}; wait"
    code = (
        "import sys; from pathlib import Path; from shiftlead import coverage as cov, stage_audit_measure as m; "
        "at = Path(sys.argv[1]); "
        "m.run_tool(cov.Tool('pytest', ('src/**',), sys.argv[2], 'lcov'), at / 'tree', at / 'pytest.report', {})"
    )
    agent = subprocess.Popen([sys.executable, "-c", code, str(at), run])
    tool = None
    try:
        _until(lambda: pids.exists() and (at / "pytest.run.json").exists(), "the tool did not start")
        tool, child = (int(x) for x in pids.read_text().split())
        agent.kill()  # the unit stops its own process alone (`KillMode=process`)
        agent.wait(20)
        assert _running(tool) and _running(child)
        yield at, tool, child
    finally:
        if agent.poll() is None:
            agent.kill()
            agent.wait(20)
        if tool is not None and (_running(tool) or _running(child)):
            os.killpg(tool, signal.SIGKILL)


def test_a_measure_begun_again_ends_the_earlier_agents_tool_before_its_slot_and_checkout(tmp_path, earlier):
    import dataclasses

    at, tool, child = earlier
    seen = []
    reach = _reach(tmp_path, report=COBERTURA)
    reach = dataclasses.replace(
        reach,
        take_slot=lambda what: seen.append(("slot", _running(tool), _running(child))) or Slot(),
        checkout=lambda tree, base: seen.append(("checkout", _running(tool), _running(child))),
    )
    store = Store(_queued(measure_by="agent-2"))
    got = stage_audit_measure.measure(store, "core", "tests", _cfg(), store.record, reach, home=tmp_path)
    assert seen == [("slot", False, False), ("checkout", False, False)]
    assert got is not None and got["measure"] == "done" and not list(at.glob("*.run.*"))


def test_a_pid_taken_since_by_another_process_is_not_signalled(tmp_path, earlier):
    at, tool, child = earlier
    f = at / "pytest.run.json"
    kept = json.loads(f.read_text())
    assert kept["pid"] == tool
    f.write_text(json.dumps({**kept, "start": kept["start"] - 1}))
    assert stage_audit_measure.end_earlier(at) is None
    assert _running(tool) and _running(child) and not f.exists()


def test_a_run_file_that_cannot_be_read_ends_nothing_and_is_dropped(tmp_path):
    for i, text in enumerate(["", "[]", '{"pid": 1, "start": null}']):
        (tmp_path / f"t{i}.run.json").write_text(text)
    assert stage_audit_measure.end_earlier(tmp_path) is None and not list(tmp_path.iterdir())


def test_an_earlier_run_that_will_not_end_ends_the_run_other_and_is_kept(tmp_path, monkeypatch):
    at = tmp_path / "audits" / "core" / "tests"
    at.mkdir(parents=True)
    (at / "pytest.run.json").write_text('{"pid": 7, "start": 8}')
    asked = []
    monkeypatch.setattr(stage_audit_measure.ownscope, "end", lambda *a: asked.append(a) or False)
    store, ended = Store(_queued()), []
    Slot.released = 0
    reach = _reach(tmp_path, report=COBERTURA, ended=ended)
    assert stage_audit_measure.measure(store, "core", "tests", _cfg(), store.record, reach, home=tmp_path) is None
    assert asked == [(7, 8)] and "pytest's run from before" in ended[0] and store.writes == [] and Slot.released == 0
    assert (at / "pytest.run.json").exists()


def test_a_tools_run_is_kept_while_it_runs_and_dropped_after(tmp_path):
    seen = tmp_path / "seen"
    run = f"while [ ! -e r.run.json ]; do sleep 0.05; done; cp r.run.json {seen}; echo $$ >> {seen}"
    stage_audit_measure.run_tool(cov.Tool("pytest", ("src/**",), run, "lcov", timeout=20), tmp_path, tmp_path / "r", {})
    kept, pid = seen.read_text().splitlines()
    assert json.loads(kept)["pid"] == int(pid) and json.loads(kept)["start"] > 0
    assert not list(tmp_path.glob("r.run*"))


def test_a_run_record_that_cannot_be_written_leaves_the_tool_running_and_the_measure_going(tmp_path, caplog):
    """TD-3231: the record is best effort; a write that fails is logged, and the tool runs to its end."""
    (tmp_path / "r.run.tmp").mkdir()  # the record's half file cannot be written
    out = tmp_path / "ran"
    tool = cov.Tool("pytest", ("src/**",), f"echo done > {out}", "lcov", timeout=20)
    stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {})
    assert out.read_text() == "done\n" and not (tmp_path / "r.run.json").exists()
    assert "the run of r was not kept" in caplog.text


def test_a_failed_tools_unwritable_output_keeps_neither_half_nor_older_output(tmp_path, monkeypatch, caplog):
    """TD-3231: the half file and an earlier run's output are removed, so no older output is read as this run's, and
    the reason names no output."""
    kept = tmp_path / "r.output"
    kept.write_text("== stdout ==\nan earlier run\n")
    real = Path.replace

    def replace(self, target):
        if self.name == "r.output.tmp":
            raise OSError("disk full")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    tool = cov.Tool("pytest", ("src/**",), "echo boom >&2; exit 3", "cobertura")
    with pytest.raises(cov.Unanswered) as e:
        stage_audit_measure.run_tool(tool, tmp_path, tmp_path / "r", {})
    assert str(e.value) == "pytest's command failed (exit 3: boom)"
    assert list(tmp_path.iterdir()) == [] and "the output of r was not kept" in caplog.text


# the body's `Waived:` list, read where whole


@pytest.mark.parametrize(
    "body, listed",
    [
        ("Waived:\n- src/a.py:45 — live only\n", {"src/a.py:45"}),
        (
            "**Waived:**\n\n- `src/a.py:4-5` — live only\n* src/b.py:1 — x\n\nsrc/c.py:9 — after\n",
            {"src/a.py:4-5", "src/b.py:1"},
        ),
        ("## Waived: src/a.py:4 — x\n## Next\n- src/b.py:1 — y\n", {"src/a.py:4"}),
        ("Nothing waived; src/a.py:4 is named here\n", None),
    ],
)
def test_the_waived_list_is_the_lines_under_its_label(body, listed):
    assert cov.waived_listed(body) == listed


def test_a_waiver_named_only_as_part_of_another_or_outside_the_list_is_refused(tmp_path):
    store = Store(_measured_run(tmp_path, {"src/a.py": [4]}))
    kw = {"waive": "src/a.py:4 — live only", "waive_max": 1, "filed": ["TD-9"]}
    for body in ("Waived:\n- src/a.py:45 — live only\n", "src/a.py:4 is waived.\n\nWaived:\n- src/b.py:1 — x\n"):
        with pytest.raises(Refused, match="does not list the waiver src/a.py:4"):
            _end(store, "findings-filed", "TD-9", body=body, **kw)
    _end(store, "findings-filed", "TD-9", body="Waived:\n- src/a.py:4 — live only\n", **kw)
    assert store.record["waived"] == ["src/a.py:4 — live only"]


def test_a_coverage_goal_entry_only_a_filing_jobs_pull_request_adds_satisfies_no_goal(monkeypatch, tmp_path):
    goal = (
        "## TD-6: y\n\n**Priority:** Medium\n\n**Cause:** coverage goal\n\n"
        "**Findings:** - pytest — whole 40% below 60% (Cause: coverage goal)\n"
    )
    monkeypatch.setattr(stage_end, "_open_entries", lambda root, d: [])
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    (tmp_path / "docs" / "ledger" / "README.md").write_text("# Ledger\n")

    class PR:
        number, head, base, state, files = 9, "h" * 40, "main", "OPEN", ("docs/ledger/TD-6.md",)

    class Facts:
        def pull_request(self, branch, number):
            return PR()

        def text_at(self, path, ref):
            return goal if ref == PR.head and path.endswith("TD-6.md") else None

    class Jobs:
        def jobs(self):
            return {"pr-9": {"kind": "filing", "object": "9", "closed_at": None}}

    wheres, goals, _ = stage_end._read_findings(Facts(), str(tmp_path), Jobs(), [], None, None)
    assert wheres == ["pytest"] and goals == set()  # its line is read, but meets no goal
    monkeypatch.setattr(stage_end, "_open_entries", lambda root, d: [goal])
    assert stage_end._read_findings(Facts(), str(tmp_path), Jobs(), [], None, None)[1] == {"pytest"}
