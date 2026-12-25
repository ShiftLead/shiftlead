"""Whether a session can take an entry is one answer (design §4.4, TD-3417, built by TD-3487): the launcher, the
kind bar, `ao repo` and the lanes' reading all read `ledger.classify`."""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta

import pytest

from sessionorc import ledger, settle, teamstore, workorders
from shiftlead import cli, stage_read, teamrun
from shiftlead.ui import org as org_mod

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
TAKEN = ("pickable", "design", "live-check")

OWNERS = ("paul", "person", "anchor", "grinder", "designer", "")
KINDS = ("build", "live-check", "design-first", "evaluation", "decision", "", "design")
GATES = ("", "decision (paul)", "decision (designer)", "TD-9000", "until 2027-01-15", "event (later)")
MARKS = ("", "settling", "needs_team", "taken")


def _text(rows: list[tuple[str, dict[str, str]]]) -> str:
    out = ["# Ledger\n"]
    for tid, fields in rows:
        out.append(f"## {tid}: entry {tid}\n**Priority:** Medium")
        out += [f"**{k}:** {v}" for k, v in fields.items() if v]
        out.append("**Status:** Open\n")
    return "\n".join(out) + "\n"


def _table() -> list[dict]:
    rows = [("TD-9000", {"Kind": "build", "Blocked by": ""})]
    for n, (owner, kind, gate) in enumerate(itertools.product(OWNERS, KINDS, GATES), start=1):
        rows.append((f"TD-{n:03d}", {"Owner": owner, "Kind": kind, "Blocked by": gate}))
    got = ledger.entries(_text(rows), today=NOW.date())
    settle.mark_waits(got, NOW)
    marked = []
    for n, mark in enumerate(MARKS):
        for e in got:
            e = {**e, "id": f"{e['id']}-{n}"}
            if mark == "settling":
                e["settling"] = {"until": (NOW + timedelta(minutes=7)).isoformat()}
            if mark == "needs_team":
                e["needs_team"] = {"why": "untagged"}
            if mark == "taken":
                e["taken"] = {"by": "claim", "why": "claimed by fix-login"}
            marked.append(e)
    return marked


def _reading(entries: list[dict], **extra) -> dict:
    return {
        "name": "repo",
        "root": "/nowhere/repo",
        "at": NOW.isoformat(),
        "prs": {},
        "ledger": {"entries": entries, "by_kind": {"no-lane": 0, **ledger.counts(entries)}},
        **extra,
    }


def _bar(r: dict) -> dict[str, int]:
    return {b["key"]: b["n"] for b in org_mod.repo_facet(r, NOW)["ledger"]["kind"]}


def _first_line_has(line: str, by_kind: dict[str, int]) -> None:
    left_out = ledger.NO_LANE_KIND if teamstore.first_shape_off() else ledger.UNDER_WAY_KIND
    for key, word in ledger.KIND_LABELS:
        if key != left_out:
            assert f" {by_kind.get(key, 0)} {word}" in line, (word, line)


def test_what_the_launcher_takes_is_what_counts_pickable_design_or_live_check(monkeypatch):
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)  # after the cut-over, where work is marked begun
    entries = _table()
    for e in entries:
        got = ledger.classify(e, NOW)
        # the launcher reads past `taken`, the count's mark alone: the pass finds the records for itself
        assert stage_read.pickable_on(e, "a-team") == (got["counts"] in TAKEN or got["held"] == "taken"), (e, got)
        assert bool(got["why"]) == bool(got["held"]), (e, got)
    counted = ledger.counts(entries)
    assert sum(counted.values()) == len(entries)
    assert all(counted[k] for k in ("for-you", "blocked", "design", "live-check", "pickable", "evaluation", "other"))
    assert counted["under-way"]
    r = _reading(entries)
    assert _bar(r) == {k: n for k, n in r["ledger"]["by_kind"].items() if n}
    line = cli._repo_line(r, teamstore.first_shape_off())
    assert f"{len(entries)} open entries" in line
    _first_line_has(line, counted)


@pytest.mark.parametrize(
    ("fields", "held", "counts", "why"),
    [
        ({"Owner": "paul", "Blocked by": "decision (paul), TD-9000"}, "decision", "for-you", "waits on your decision"),
        ({"Owner": "paul", "Blocked by": "TD-9000"}, "blocked", "blocked", "blocked by TD-9000"),
        ({"Blocked by": "decision (ann)"}, "other-decision", "other", "waits on decision (ann), which nobody"),
        ({"Owner": "person", "Blocked by": "until 2027-01-15"}, "waiting", "blocked", "waits until 2027-01-15"),
        ({"Owner": "person", "Kind": "decision"}, "person", "for-you", "yours to start"),
        ({"Owner": "anchor"}, "anchor", "other", "Owner: anchor is retired"),
        ({"Kind": "evaluation"}, "evaluation", "evaluation", "no lane takes an evaluation"),
        ({"Kind": "decision"}, "kind", "other", "Kind: decision is no work a session takes"),
        ({"Kind": "design"}, "kind", "other", "Kind: design is no kind"),
        ({}, "", "pickable", ""),
    ],
)
def test_the_first_row_that_holds_decides(fields, held, counts, why):
    rows = [("TD-9000", {}), ("TD-001", fields)]
    e = settle.mark_waits(ledger.entries(_text(rows), today=NOW.date()), NOW)[1]
    got = ledger.classify(e, NOW)
    assert (got["held"], got["counts"]) == (held, counts) and got["why"].startswith(why), got
    assert got["page"] == e["for_page"]


def test_an_unknown_kind_is_flagged_with_its_word():
    got = ledger.entries(_text([("TD-001", {"Kind": "design"})]))
    assert ledger.flags(got) == [
        "TD-001: Kind: design is no kind — use build, design-first, live-check, evaluation or decision"
    ]


def test_the_bars_hovers_split_for_you_and_blocked():
    rows = [
        ("TD-001", {"Blocked by": "decision (paul)"}),
        ("TD-002", {"Owner": "person"}),
        ("TD-003", {"Blocked by": "TD-001"}),
        ("TD-004", {"Blocked by": "until 2027-01-15"}),
        ("TD-005", {}),
    ]
    got = settle.mark_waits(ledger.entries(_text(rows), today=NOW.date()), NOW)
    got[4]["settling"] = {"until": (NOW + timedelta(minutes=7)).isoformat()}
    titles = org_mod.repo_facet(_reading(got), NOW)["ledger"]["kind_titles"]
    assert titles["for-you"] == "2 for you: 1 to answer, 1 yours to start"
    assert titles["blocked"] == "3 blocked: 1 on another entry, 1 on a date or an event, 1 settling"


# ── each team's share and its rest ───────────────────────────────────────────────────────────────


def _share_reading() -> dict:
    rows = [
        ("TD-001", {"Owner": "grinder", "Kind": "build"}),
        ("TD-002", {"Kind": "build"}),
        ("TD-003", {"Owner": "techlead", "Kind": "build"}),
        ("TD-004", {"Owner": "person", "Kind": "build"}),
        ("TD-005", {"Owner": "grinder", "Kind": "build", "Team": "b-team"}),
        ("TD-006", {"Owner": "designer", "Kind": "design-first"}),
        ("TD-007", {"Kind": "build", "Blocked by": "until 2027-01-15"}),
    ]
    got = settle.mark_waits(ledger.entries(_text(rows), today=NOW.date()), NOW)
    decided = workorders.entry({"id": "board:k", "title": "a decided line", "decided": {"text": "Go"}})
    red = workorders.entry({"id": "pr:9", "title": "a red PR"})
    red["pr_order"] = True
    return _reading(got, work_orders={"orders": [decided]}, pr_orders={"orders": [red]})


def _fleet(root: str) -> list[dict]:
    return [
        {"id": "g", "name": "g", "team": "a-team", "repo": root, "lane": ["free-pick", "owner:grinder"]},
        {"id": "d", "name": "d", "team": "a-team", "repo": root, "lane": ["design-first", "owner:designer"]},
    ]


def test_before_the_cut_over_each_share_and_rest_make_the_pickable_count(monkeypatch):
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: False)
    r = _share_reading()
    lanes = teamrun.repo_lanes(teamrun.lane_entries(r), r["root"], _fleet(r["root"]))
    got = lanes["a-team"]
    others = 1  # TD-005, b-team's
    pickable = r["ledger"]["by_kind"]["pickable"]
    assert pickable == 4  # TD-001, 002, 003, 005: not the person's, not the waiting one, no work order
    assert got["pickable"] == ["TD-001", "TD-002"]
    assert len(got["pickable"]) + sum(o["n"] for o in got["rest"]) == pickable - others
    assert sorted(got["orders"]) == ["board:k", "pr:9"]
    assert got["members"][0]["ids"] == ["TD-001", "TD-002", "board:k", "pr:9"]  # never the person's TD-004
    assert got["waiting"] == {"until": ["TD-007"], "event": []}
    hover = org_mod.lanes_line("a-team", got, r["ledger"]["by_kind"])["titles"]["pickable"]
    assert hover == "4 pickable · 2 in a-team's lanes · techlead 1"
    r["lanes"] = lanes
    line = cli._repo_line(r)
    assert " 4 pickable (a-team 2 · techlead 1)," in line and "1 decided board line, 1 red PR nobody holds" in line


def test_after_the_cut_over_no_share_and_no_rest_is_said(monkeypatch):
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    r = _share_reading()
    lanes = teamrun.repo_lanes(teamrun.lane_entries(r), r["root"], _fleet(r["root"]))
    assert lanes == {}
    assert org_mod.team_lanes("a-team", _fleet(r["root"]), r) is None
    r["lanes"] = lanes
    line = cli._repo_line(r, off=True)
    assert " 4 pickable, 1 design, 1 for you," in line and "a-team" not in line and "no lane" not in line


# ── an unserved repo ─────────────────────────────────────────────────────────────────────────────


def test_an_unserved_repos_numbers_add_up_to_its_open_entries():
    rows = [
        ("TD-001", {"Kind": "build"}),
        ("TD-002", {"Owner": "person", "Kind": "build"}),
        ("TD-003", {"Kind": "build", "Blocked by": "until 2027-01-15"}),
        ("TD-004", {"Kind": "build"}),
        ("TD-005", {"Kind": "design-first"}),
        ("TD-006", {"Kind": "live-check"}),
        ("TD-007", {"Owner": "anchor", "Kind": "build"}),
    ]
    got = settle.mark_waits(ledger.entries(_text(rows), today=NOW.date()), NOW)
    got[3]["needs_team"] = {"why": "untagged"}
    r = _reading(got)
    cli._classified(r)
    cli._unserved_lanes(r)
    by_kind = r["ledger"]["by_kind"]
    assert sum(by_kind.values()) == len(got)
    assert (by_kind["unserved"], by_kind["for-you"], by_kind["blocked"], by_kind["other"]) == (3, 1, 2, 1)
    assert [f.split(" — ")[0] for f in ledger.flags(got)] == ["TD-007: Owner: anchor is retired"]
    assert not any(by_kind[k] for k in TAKEN)
    assert [e["counts"] for e in got] == ["unserved", "for-you", "blocked", "blocked", "unserved", "unserved", "other"]
    assert [cli._repo_list(e) for e in got] == ["", "", "blocked", "blocked", "", "", ""]


def test_ao_repos_rows_follow_the_count():
    rows = [
        ("TD-001", {"Kind": "build"}),
        ("TD-002", {"Owner": "person", "Kind": "build"}),
        ("TD-003", {"Kind": "build", "Blocked by": "until 2027-01-15"}),
        ("TD-004", {"Kind": "design-first"}),
        ("TD-005", {"Kind": "live-check"}),
        ("TD-006", {"Kind": "live-check", "Blocked by": "event (live)"}),
        ("TD-007", {"Kind": "build", "Blocked by": "TD-001"}),
        ("TD-008", {"Owner": "person", "Kind": "build", "Blocked by": "until 2027-01-15"}),
    ]
    got = settle.mark_waits(ledger.entries(_text(rows), today=NOW.date()), NOW)
    assert [cli._repo_list(e) for e in got] == ["pickable", "", "blocked", "design", "pickable", "blocked", "", ""]


# ── agent-cadence's ledger of 2026-12-17 (TD-3417) ───────────────────────────────────────────────

AC = [
    ("TD-065", {"Type": "feature", "Blocked by": "decision (Paul)"}),
    ("TD-144", {"Type": "feature", "Blocked by": "decision (Paul)"}),
    ("TD-182", {"Owner": "grinder", "Kind": "build", "Blocked by": "shiftlead#TD-1200"}),
    ("TD-247", {"Owner": "person"}),
    ("TD-249", {"Owner": "person", "Type": "feature"}),
    ("TD-261", {"Owner": "paul"}),
    ("TD-269", {"Owner": "paul", "Blocked by": "decision (paul)"}),
    ("TD-282", {"Owner": "grinder", "Kind": "build", "Blocked by": "decision (Paul), until 2027-01-15"}),
    ("TD-297", {"Owner": "grinder", "Kind": "build", "Blocked by": "event (ledgerboard-ask-release)"}),
    ("TD-301", {"Owner": "grinder", "Kind": "design-first"}),
]


def test_agent_cadences_ledger_reads_no_pickable_and_the_persons_entries_for_you():
    got = settle.mark_waits(ledger.entries(_text(AC), today=NOW.date()), NOW)
    bar = _bar(_reading(got))
    assert "pickable" not in bar and sum(bar.values()) == 10
    counts = {e["id"]: ledger.classify(e)["counts"] for e in got}
    assert [counts[i] for i in ("TD-247", "TD-249", "TD-261")] == ["for-you"] * 3
