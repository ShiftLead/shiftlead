"""An audit that brings the person one short list (design §4.9c *An audit looks for work that earns too little*,
TD-3645): the flow's `list:` and check rule 10, when it starts, the end's check of the one entry, the record's `ends`
and what a run is told. No test here names the audit or a brief for the code's sake: `list:` alone makes it one."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
import test_stage_audit_filing as sf
import test_stage_audit_pass as ap
from test_stage_audit_start import made, wise, world

from shiftlead import flow3, stage_audit, stage_audit_filing, stage_audit_pass, stage_audit_start, stage_start
from shiftlead.stage_audit_end import end_audit
from shiftlead.stage_audit_filing import Filing, list_refusal
from shiftlead.stage_end import Refused

pytestmark = pytest.mark.unit

NOW = ap.NOW
store = ap.store
root = ap.root
__all__ = ["world"]  # the fixture a run's session is made in


def stamp(at: datetime) -> str:
    return ap.stamp(at)


# -- the flow's key and check rule 10 --------------------------------------------------------------------------------


def checked(**audit) -> str:
    bad: list[str] = []
    a = {"name": "Waste", "model": "opus", "every": "60 days", "list": 5, "brief": "code", **audit}
    flow3._audits([a], ("opus",), "package", None, flow3._read, bad)
    return "\n".join(bad)


@pytest.mark.parametrize("every", ["60 days", "6 hours", "never"])
def test_list_stands_beside_a_clock_of_hours_days_or_never(every):
    assert checked(every=every) == ""


@pytest.mark.parametrize(
    "more",
    [
        {"touching": ["src/**"]},
        {"batch": {"by": "cause", "max": 5}},
        {"fixes": {"paths": ["docs/**"], "to": "Review"}},
        {"coverage": {"tools": [{"name": "p", "paths": ["src/**"], "run": "x", "format": "lcov"}]}},
    ],
)
def test_list_is_refused_beside_touching_batch_fixes_and_coverage(more):
    (key,) = more
    assert f"`{key}:` is refused beside `list:` (rule 10)" in checked(**more)


def test_list_is_refused_beside_a_count_of_merged_pull_requests_and_as_no_number():
    assert "not a count of merged pull requests" in checked(every="10 merged-pull-requests")
    for bad in (0, "5", True, None):
        assert "whole number of findings from 1" in checked(list=bad)
        assert flow3.list_of({"list": bad}) is None
    assert flow3.list_of({"list": 5}) == 5


# -- when it starts --------------------------------------------------------------------------------------------------


AUDIT = {"name": "docs", "model": "m", "every": "60 days", "list": 5}


def facts(*teams: str, **kw) -> stage_audit_pass.AuditFacts:
    teams = teams or ("t",)
    docs = {t: {"audits": [dict(AUDIT)]} for t in teams}
    return stage_audit_pass.AuditFacts(**{"now": NOW, "started": teams, "docs": docs, "may_start": True, **kw})


class World(ap.World):
    def __init__(self, *, born: timedelta = timedelta(days=400), states=None, entries=None, **kw):
        super().__init__(**kw)
        self.born, self.states, self.entries = NOW - born, states or {}, entries or {}
        self.told: list = []

    def reach(self):
        base = super().reach()

        def start(team, key, base_, came, freed=False, listed=None, **k):
            self.told.append(listed)
            return base.start(team, key, base_, came, freed=freed, **k)

        return stage_audit_pass.AuditReach(
            start=start,
            claim=base.claim,
            end=base.end,
            head=base.head,
            merged_since=base.merged_since,
            born=lambda: self.born,
            pr_state=self.states.get,
            entry_open=self.entries.get,
        )


def passed(store, w, f=None):
    return stage_audit_pass.audit_pass(store, f or facts(), w.reach())


def ended(days: int, *ends, **over) -> dict:
    at = stamp(NOW - timedelta(days=days))
    return {"started_at": at, "holder": None, "base": "b1", "offers": 1, "ended": None, "ends": list(ends), **over}


def an_end(entry="TD-9", pr=7, outcome="findings-filed") -> dict:
    return {"at": "2026-09-01T00:00:00Z", "outcome": outcome, "entry": entry, **({"pr": pr} if pr else {})}


def test_a_young_repo_waits_and_an_old_one_starts_at_once(store):
    w = World(born=timedelta(days=59))
    (got,) = passed(store, w)
    assert got.act is None and w.started == []
    w = World(born=timedelta(days=61))
    (got,) = passed(store, w)
    assert got.act.name == "start" and got.made.made and len(w.started) == 1
    assert w.told == [{"ends": [], "last": None}]


def test_a_first_commit_that_cannot_be_read_starts_nothing(store):
    w = World()
    w.born = None
    assert passed(store, w)[0].act is None and w.started == []


def test_two_teams_on_one_flow_start_one_run_and_the_other_waits_on_its_clock(store):
    w = World()
    f = facts("a", "b")
    steps = passed(store, w, f)
    assert [s.act.name if s.act else None for s in steps] == ["start", None]
    assert [t for t, *_ in w.started] == ["a"]
    # ended, the clock is still the repo's: the other team waits 60 days from the first team's start
    run = store.audit("a", "docs")
    store.put_audit("a", "docs", stage_audit.finished(run, "other", "x", NOW))
    assert [s.act for s in passed(store, w, facts("b", now=NOW + timedelta(days=59)))] == [None]
    (got,) = passed(store, w, facts("b", now=NOW + timedelta(days=61)))
    assert got.act.name == "start" and w.told[-1]["last"] == stamp(NOW)
    assert store.audit("b", "docs")["last_start"] == stamp(NOW)


def test_a_start_carries_the_newest_records_ends_from_another_team(store):
    store.put_audit("a", "docs", ended(90, an_end()))
    w = World(states={7: "MERGED"}, entries={"TD-9": False})
    (got,) = passed(store, w, facts("b"))
    assert got.made.made and store.audit("b", "docs")["ends"] == [an_end()]
    assert w.told[-1]["ends"] == [an_end()]


@pytest.mark.parametrize(
    ("states", "entries"),
    [
        ({7: "MERGED"}, {"TD-9": True}),  # the entry is open in the ledger
        ({7: "OPEN"}, {}),  # its filing pull request is
        ({}, {}),  # the pull request could not be read
        ({7: "MERGED"}, {}),  # merged, the entry found neither open nor archived
    ],
)
def test_an_open_list_and_an_open_filing_pull_request_each_hold_the_next_run_back(store, states, entries):
    store.put_audit("t", "docs", ended(90, an_end()))
    w = World(states=states, entries=entries)
    (got,) = passed(store, w)
    assert got.act is None and w.started == []


def test_an_answered_list_and_an_end_that_named_none_let_the_next_run_start(store):
    for end, states, entries in (
        (an_end(), {7: "MERGED"}, {"TD-9": False}),
        (an_end(entry=None, pr=None, outcome="nothing-found"), {}, {}),
    ):
        store.put_audit("t", "docs", ended(90, end))
        w = World(states=states, entries=entries)
        assert passed(store, w)[0].made.made and store.audit("t", "docs")["ends"] == [end]


def test_a_list_closed_unmerged_is_dropped_from_the_ends_and_does_not_hold_the_next_run(store):
    first = an_end(entry="TD-8", pr=3)
    store.put_audit("t", "docs", ended(90, first, an_end(), read_from="b0"))
    w = World(states={7: "CLOSED"})
    (got,) = passed(store, w)
    assert got.made.made
    run = store.audit("t", "docs")
    assert run["ends"] == [first], "the closed list reached nobody"
    assert run["read_from"] == "b0", "no range is given back"


def test_another_teams_run_under_way_holds_the_clock_until_its_team_stops_and_its_session_is_gone(store):
    store.put_audit("a", "docs", {**ended(90), "holder": "s-a"})
    w = World()
    live = {"s-a": ap.session("s-a")}
    assert passed(store, w, facts("b", started=("a", "b")))[0].act is None
    assert passed(store, w, facts("b", sessions=live))[0].act is None, "stopped, its session still running"
    assert passed(store, w, facts("b"))[0].made.made, "stopped and gone: the run holds nothing"


@pytest.mark.parametrize("state", [None, "exited"], ids=["gone", "exited"])
def test_a_teams_own_lost_run_another_team_has_run_past_is_ended_and_not_offered_again(store, state):
    store.put_audit("a", "docs", {**ended(200), "holder": "s-a"})
    w = World(states={7: "OPEN"})
    assert passed(store, w, facts("b"))[0].made.made, "a is stopped and its session over"
    run = stage_audit.finished(store.audit("b", "docs"), "findings-filed", "TD-9", NOW, listed=True, entry="TD-9")
    store.put_audit("b", "docs", {**run, "ends": [an_end()]})
    sessions = {} if state is None else {"s-a": ap.session("s-a", state=state)}
    got = passed(store, w, facts("a", "b", sessions=sessions))[0]
    assert (got.act.name, got.act.case) == ("drop", stage_audit.SUPERSEDED) and got.made.made
    mine = store.audit("a", "docs")
    assert mine["holder"] is None and mine["ended"]["outcome"] == "lost"
    assert mine["started_at"] == stamp(NOW - timedelta(days=200)), "b's record stays the one read"
    assert [t for t, *_ in w.started] == ["b"]
    assert [s.act for s in passed(store, w, facts("a", "b", now=NOW + timedelta(days=90)))] == [None, None]


def test_born_and_entry_open_are_read_from_the_default_branch(root):
    born = stage_audit_pass.born(root, "main")()
    assert born is not None and born <= datetime.now(UTC)
    assert stage_audit_pass.born(root, "nope")() is None
    for path in ("docs/ledger/TD-1.md", "docs/ledger/archive/TD-2.md"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("x\n")
    ap.git(root, "add", "-A")
    ap.git(root, "commit", "-q", "-m", "ledger")
    is_open = stage_audit_pass.entry_open(root, "main", "docs/ledger")
    assert (is_open("TD-1"), is_open("TD-2"), is_open("TD-3")) == (True, False, None)


# -- the end's check of the one entry --------------------------------------------------------------------------------


ANSWERS = "**Answers:** The recommended ones (default) | All of them | Only these: <numbers> | None"
LIFTS = "**Lifts:** The recommended ones | All of them | Only these: <numbers> | None"


def listed(
    n: int = 2,
    *,
    blocked: str = "decision (paul)",
    ask: str | None = "**Ask:** Which of these?",
    answers: str | None = ANSWERS,
    lifts: str | None = LIFTS,
    findings: list[str] | None = None,
) -> str:
    lines = findings if findings is not None else [f"- {i}. thing {i}, saving a day" for i in range(1, n + 1)]
    body = [ask, answers, lifts, "**Findings:** " + "\n".join(lines) if lines else None, "**Fix:** x"]
    head = f"## TD-9: the list\n\n**Priority:** High\n**Blocked by:** {blocked}\n\n"
    return head + "\n\n".join(x for x in body if x) + "\n"


def check(text: str, *, named=("TD-9",), added=("TD-9",), cap: int = 5, state: str = "OPEN"):
    pr = Filing(7, state, sf.HEAD, False, tuple(added))
    return list_refusal(list(named), pr, 7, cap, lambda _t: text)


def test_a_whole_list_is_accepted():
    assert check(listed()) is None
    assert check(listed(5)) is None


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (listed(blocked="TD-3"), "not blocked by `decision (<person>)`"),
        (listed(ask=None), "no `**Ask:**`"),
        (listed(answers=None, lifts=None), "no `**Answers:**`"),
        (listed(lifts=None), "no `**Lifts:**`"),
        (listed(lifts=LIFTS.replace(" | None", "")), "leaves out `None`"),
        (listed(lifts=LIFTS.replace("Only these: <numbers> | ", "")), "leaves out `Only these: <numbers>`"),
        (listed(lifts=LIFTS.replace("Only these: <numbers>", "Only these: 1, 2")), "leaves out `Only these"),
        (listed(findings=[]), "no `**Findings:**`"),
        (listed(6), "past the list's 5"),
        (listed(findings=["- 1. a", "- 3. b"]), "is not finding 2"),
        (listed(findings=["- 2. a", "- 1. b"]), "is not finding 1"),
    ],
)
def test_the_end_refuses_a_list_that_is_not_one(text, said):
    got = check(text)
    assert got is not None and said in got and "TD-9" in got, got


def test_the_end_refuses_two_entries_and_a_merged_filing_pull_request():
    assert "one entry" in check(listed(), named=("TD-9", "TD-10"), added=("TD-9", "TD-10"))
    assert "adds TD-10" in check(listed(), added=("TD-9", "TD-10"))
    got = check(listed(), state="MERGED")
    assert "under `list:` the end comes before the merge" in got and "earns too little" in got


def end(record, reason="TD-9", *, outcome="findings-filed", filing: int | None = 7, refused: str | None = None):
    st = sf.Store(record)
    end_audit(
        st,
        sf.REF,
        sf.ME,
        outcome,
        reason,
        team="core",
        given=lambda: [{"id": t, "by": sf.ME, "at": "2026-12-09T10:30:00Z"} for t in ("TD-9", "TD-10")],
        now=lambda: sf.NOW,
        filing=filing,
        listed=lambda _t, _k: 5,
        check_list=lambda named, n, cap: (refused, sf.HEAD),
    )
    return st.record


def test_an_accepted_list_is_kept_in_ends_marked_for_the_gate_and_handed_to_no_range():
    rec = end(sf.run())
    at = "2026-12-09T12:00:00Z"
    assert rec["ends"] == [{"at": at, "outcome": "findings-filed", "entry": "TD-9", "pr": 7}]
    assert stage_audit.filing_merging(rec) == 7 and "handed" not in rec


def test_ends_hold_two_at_most_and_a_lost_or_other_run_writes_none():
    old = [an_end("TD-1"), an_end("TD-2")]
    rec = end(sf.run(ends=old), "looked", outcome="nothing-found", filing=None)
    assert [e["entry"] for e in rec["ends"]] == ["TD-2", None]
    assert end(sf.run(ends=old), "broke", outcome="other", filing=None)["ends"] == old
    lost = stage_audit.rested(sf.run(ends=old), stage_audit.AuditAct("rest", "lost"), "c1", sf.NOW)
    assert lost["ends"] == old


@pytest.mark.parametrize(("reason", "filing"), [("TD-9", None), ("TD-9 and TD-10", 7), ("nothing to name", 7)], ids=str)
def test_under_list_findings_filed_names_one_entry_and_its_filing_pull_request(reason, filing):
    with pytest.raises(Refused, match="under `list:`|`--filing` goes with"):
        end(sf.run(), reason, filing=filing)


def test_a_refused_list_writes_nothing():
    with pytest.raises(Refused, match="no Ask"):
        end(sf.run(), refused="TD-9 has no Ask")


# -- what a run is told ----------------------------------------------------------------------------------------------


def test_a_run_under_list_is_told_the_last_start_its_ends_and_the_cap_and_no_range():
    audit = {"name": "Waste", "every": "60 days", "list": 5}
    got = {"last": "2026-10-10T09:00:00Z", "ends": [an_end()]}
    text = stage_audit_start.told(audit, team="core", base="b" * 40, read_from="a" * 40, listed=got)
    assert "at most 5 findings" in text and "`Lifts:`" not in text and "**Lifts:**" in text
    assert "started on 2026-10-10" in text and "the list `TD-9`" in text
    assert "no range of pull requests" in text and "git log" not in text and "a" * 40 not in text
    assert "group the findings by cause" not in text and "--filing <n>" in text
    first = stage_audit_start.told(audit, team="core", base="b" * 40, listed={"last": None, "ends": []})
    assert "No run of this audit here came before" in first and "It has no last ends." in first


def test_the_end_reads_the_audits_list_from_the_teams_flow(store):
    from shiftlead import stage_end

    store.put_flow("t", "audits:\n- {name: Docs, every: 60 days, list: 4}\n")
    assert stage_end._audit_list(store, "t", "docs") == 4
    assert stage_end._audit_list(store, "t", "none") is None
    assert stage_audit_filing.cap_of({"audits": [{"name": "docs", "list": 4}]}, "docs") is None


# -- the brief and the built-in's *Waste audit* (TD-3646) ------------------------------------------------------------


def waste_brief() -> str:
    return (flow3.STANDARD_DIR / "waste.md").read_text(encoding="utf-8")


def test_the_waste_brief_without_list_is_refused():
    bad: list[str] = []
    audit = {"name": "Waste", "model": "opus", "every": "60 days", "brief": "waste"}
    flow3._audits([audit], ("opus",), "package", None, flow3._read, bad)
    assert "the `waste` brief needs `list:`" in "\n".join(bad)
    assert checked(brief="waste") == ""


def test_the_builtin_passes_the_check_with_its_waste_audit():
    got = flow3.check_file(flow3.PACKAGE_DIR / "design-wise" / flow3.FILE)
    assert got.usable, got.problems
    want = {"name": "Waste audit", "model": "opus", "every": "60 days", "list": 5, "brief": "waste"}
    assert wise()["audits"][-1] == want


def test_the_waste_brief_names_no_repo():
    # the tool's own file and branch names are every project's
    brief = waste_brief().lower().replace(".shiftlead.yml", "").replace("shiftlead/state", "")
    assert re.findall(r"shiftlead|sessionorc|agent-cadence|ledgerboard|samscrape|contractmatch", brief) == []


def test_the_waste_brief_asks_for_each_designs_third_answer_over_180_days():
    brief = waste_brief()
    for words in (
        "design entries archived in the 180 days before this run",
        "since the audit's last start here where that is longer ago",
        "`Worth keeping:`",
        "third answer says what would show the design is not worth keeping",
        "so is a design with no such section",
    ):
        assert words in brief


def test_a_waste_runs_prompt_has_the_brief_its_cap_and_its_last_ends_and_no_range(world):
    listed = {"last": "2026-07-01T00:00:00Z", "ends": [an_end()]}
    prompt = made(world, "Waste audit", base="c" * 40, listed=listed).launch.prompt
    assert stage_start._body(waste_brief()) in prompt
    assert "at most 5 findings" in prompt and "`TD-9`" in prompt and "2026-07-01" in prompt
    assert "git log --first-parent" not in prompt and "The run counts from" not in prompt
