"""Work already begun is counted apart (design §4.4, TD-3530): an entry an open stage record names, one whose open pull
request the offer waits on, and one a live session has claimed count *under way*, and keep nothing from an offer."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from sessionorc import ledger, reports, teamstore
from sessionorc.agent_common import LEASE_TTL
from sessionorc.models import ProgressEntry, Session
from shiftlead import cli, stage_acts, stage_read, stage_tick, stage_work
from shiftlead.ui import org as org_mod
from shiftlead.ui import repo as repo_ui

NOW = datetime.now(UTC)


class Store:
    """What `stage_tick._taken` reads of a `StageStore`."""

    def __init__(self, entries: dict[str, Any], jobs: dict[str, Any] | None = None) -> None:
        self._got = (entries, jobs or {})

    def reading(self):
        return contextlib.nullcontext()

    def entries(self):
        return self._got[0]

    def jobs(self):
        return self._got[1]

    def seen(self):
        return self._got[0]

    def seen_jobs(self):
        return self._got[1]

    def audits(self):
        return {}


def record(stage: str = "review", **over: Any) -> dict[str, Any]:
    return {"team": "grind", "stage": stage, "holder": None, "waits": None, "closed_at": None, **over}


def pr(number: int, tid: str, **over: Any) -> dict[str, Any]:
    head = f"sha{number}"
    base = {"number": number, "branch": f"{tid.lower()}-work", "state": "open", "head": head}
    return {**base, "filing": False, "filing_head": head, **over}


def entry(tid: str, **over: Any) -> dict[str, Any]:
    base = {"id": tid, "title": tid, "kind": "build", "owner": "grinder", "pickable": "yes", "for_page": "pickable"}
    return {**base, "blocked_by": [], **over}


RECORDS = {
    "TD-1": record(holder="s1"),
    "TD-2": record(waits="person"),
    "TD-3": record(waits="merging"),
    "TD-4": record("build"),
    "TD-5": record(closed_at="2026-12-01T00:00:00Z"),
}
PRS = [
    pr(6, "TD-6", draft=True),
    pr(7, "TD-7"),  # held by a live session
    pr(8, "TD-8"),  # an open job's
    pr(9, "TD-9", outside=True, author="ann"),
    pr(10, "TD-10", filing_head="old"),  # its files unread at its head
    pr(11, "TD-11"),  # free to take
    pr(12, "TD-12", outside=reports.LOGIN_UNREAD),
]
ENTRIES = [entry(f"TD-{n}") for n in range(1, 14)]


def taken(monkeypatch: pytest.MonkeyPatch, prs: Any = PRS) -> dict[str, Any] | None:
    monkeypatch.setattr(stage_tick, "held_read", lambda *a, **kw: frozenset({7}))
    store = Store(RECORDS, {"pr-8": {"closed_at": None}})
    reading = None if prs is None else {"open": prs, "recent": []}
    return stage_tick._taken(store, Path("/r"), ENTRIES, reading, None, {}, "h")


def test_the_pass_marks_each_open_record_and_each_pull_request_the_offer_waits_on(monkeypatch):
    got = taken(monkeypatch)
    assert got is not None
    assert {tid: m["why"] for tid, m in got.items()} == {
        "TD-1": "at Review, a session on it",
        "TD-2": "at Review, waiting on you",
        "TD-3": "at Review, merging",
        "TD-4": "at Build, its next session not started yet",
        "TD-6": "#6 is a draft",
        "TD-7": "#7 is held by a live session",
        "TD-8": "#8 is an open job's",
        "TD-9": "#9 is ann's, not handed over",
        "TD-10": "#10's files have not been read at its head",
        "TD-12": f"#12: {reports.LOGIN_UNREAD}, so whose it is is not known",
    }


def test_what_cannot_be_read_gives_no_answer(monkeypatch):
    assert taken(monkeypatch, prs=None) is None


def test_an_entry_taken_and_also_held_counts_by_what_holds_it():
    mark = {"by": "stage", "why": "at Review, waiting on you"}
    assert ledger.classify(entry("TD-1", blocked_by=["decision (paul)"], taken=mark))["counts"] == "for-you"
    assert ledger.classify(entry("TD-1", parts_open=["TD-2"], taken=mark))["counts"] == "blocked"


def test_the_marks_are_replaced_and_the_reading_given_is_left_alone():
    led = {"entries": [entry("TD-1", taken={"by": "claim", "why": "claimed by a"}), entry("TD-2")]}
    got = ledger.mark_taken(led, {"TD-2": {"by": "pr", "why": "#2 is a draft"}})
    assert ["taken" in e for e in got["entries"]] == [False, True]
    assert ["taken" in e for e in led["entries"]] == [True, False]
    assert got["by_kind"]["pickable"] == 1 and got["by_kind"]["under-way"] == 1  # rebuilt over the marks


# ── what draws it ────────────────────────────────────────────────────────────────────────────────


def _repo(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": "r",
        "root": "/r",
        "at": NOW.isoformat(),
        "prs": {"open": []},
        "ledger": {"entries": entries, "by_kind": ledger.counts(entries)},
    }


def _begun(n: int) -> list[dict[str, Any]]:
    return [entry(f"TD-{i}", taken={"by": "claim", "why": f"claimed by w{i}"}) for i in range(1, n + 1)]


def test_the_bar_draws_under_way_and_its_hover_names_ten(monkeypatch):
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    facet = org_mod.repo_facet(_repo(_begun(12)), NOW)["ledger"]
    assert [(b["key"], b["n"]) for b in facet["kind"]] == [("under-way", 12)]
    title = facet["kind_titles"]["under-way"]
    assert title.startswith("12 under way: TD-1 claimed by w1 · TD-2 claimed by w2 · ")
    assert title.endswith("TD-10 claimed by w10 · … and 2 more")


def test_ao_repo_counts_it_and_lists_it_on_no_other_list():
    r = _repo(_begun(2))
    assert " 2 under way, " in cli._repo_line(r, True)
    assert "under way" not in cli._repo_line(r, False)
    cli._classified(r)
    assert [cli._repo_list(e) for e in r["ledger"]["entries"]] == ["", ""]


def test_the_repo_page_keeps_it_in_its_stages_column_and_the_segment_lands_there(monkeypatch):
    monkeypatch.setattr(teamstore, "first_shape_off", lambda: True)
    lists = repo_ui.ledger_lists(_repo(_begun(1)), [])
    assert "under-way" not in [x["key"] for x in lists]
    row = next(x for x in lists if x["key"] == "pickable")["rows"][0]
    assert (row["counts"], row["why"]) == ("under-way", "claimed by w1")


# ── the home's marking ───────────────────────────────────────────────────────────────────────────


def _claimer(name: str, ref: str, *, age: timedelta = timedelta(0), source: str = "declared", **over: Any) -> Session:
    at = (datetime.now(UTC) - age).isoformat()
    over.setdefault("repo", "/w/r")
    s = Session(id=f"ao-{name}", name=name, kind="agent", dir="/w", adapter="shell", host="h", **over)
    s.progress = [ProgressEntry(ref=ref, status="claimed", source=source, at=at)]
    return s


async def test_the_home_marks_claims_and_keeps_the_passs_answer(agent, tmp_path, monkeypatch):
    from conftest import park_ticks

    await park_ticks(agent)
    agent._first_shape_off = True
    agent._stage_teams = {"grind": "r"}
    root = str(tmp_path / "r")
    records = [
        _claimer("live", "TD-1"),
        _claimer("derived", "TD-2", source="derived"),
        _claimer("lapsed", "TD-3", age=LEASE_TTL + timedelta(minutes=1)),
        _claimer("gone", "TD-4", state="exited"),
    ]
    monkeypatch.setattr(agent, "_graph", lambda: {s.id: s for s in records})
    led = {"entries": [entry(f"TD-{n}") for n in range(1, 7)]}
    agent._repos[root] = {
        "ledger": {"entries": [entry("TD-5", taken={"by": "stage", "why": "at Build, merging"})]},
    }
    reading = {"ledger": led}
    agent._mark_reading(root, reading)
    marks = {e["id"]: e.get("taken", {}).get("why") for e in reading["ledger"]["entries"]}
    # before the first pass since the start the stored stage and pr marks are carried
    assert marks == {"TD-1": "claimed by live", "TD-2": None, "TD-3": None, "TD-4": None,
                     "TD-5": "at Build, merging", "TD-6": None}  # fmt: skip
    assert reading["ledger"]["by_kind"]["under-way"] == 2

    # the pass's answer replaces the carried marks, and is not overridden by a claim
    agent._taken["r"] = {"TD-1": {"by": "pr", "why": "#1 is a draft"}}
    agent._repos[root] = reading
    sent: list[dict[str, Any]] = []

    async def broadcast(event: dict[str, Any]) -> None:
        sent.append(event)

    monkeypatch.setattr(agent, "_broadcast", broadcast)
    await agent._retake(root)
    marks = {e["id"]: e.get("taken", {}).get("why") for e in agent._repos[root]["ledger"]["entries"]}
    assert marks["TD-1"] == "#1 is a draft" and marks["TD-5"] is None and [e["event"] for e in sent] == ["repos"]
    await agent._retake(root)
    assert len(sent) == 1, "nothing moved, nothing sent"

    records.clear()  # the claim is dropped and the answer empties: no new ledger reading
    agent._taken["r"] = {}
    await agent._retake(root)
    assert agent._repos[root]["ledger"]["by_kind"].get("under-way", 0) == 0 and len(sent) == 2

    # a repo no switched team names loses its answer and its marks
    records.append(_claimer("live", "TD-1"))
    await agent._retake(root)
    agent._stage_teams = {}
    await agent._drop_taken()
    assert "r" not in agent._taken
    assert not any("taken" in e for e in agent._repos[root]["ledger"]["entries"])


async def test_what_a_pass_would_offer_afresh_is_exactly_what_counts_pickable(agent, tmp_path, monkeypatch):
    """§4.4 *The test*: the records and pull requests as the pass marks them and the claims as the home marks them,
    held to the offer's own test of an entry with no open record (`stage_acts._first_offer`), its team's room aside,
    and to the grant a session asking for the entry would get (`_lease_holder`)."""
    from conftest import park_ticks

    await park_ticks(agent)
    agent._first_shape_off = True
    agent._stage_teams = {"grind": "r"}
    claimed = [
        _claimer("live", "TD-14"),
        _claimer("derived", "TD-15", source="derived"),
        _claimer("lapsed", "TD-16", age=LEASE_TTL + timedelta(minutes=1)),
        _claimer("gone", "TD-17", state="exited"),
    ]
    monkeypatch.setattr(agent, "_graph", lambda: {s.id: s for s in claimed})
    entries = [*ENTRIES, *(entry(f"TD-{n}") for n in range(14, 18))]
    agent._taken["r"] = taken(monkeypatch) or {}
    reading = {"ledger": {"entries": entries}}
    agent._mark_reading(str(tmp_path / "r"), reading)
    marked = reading["ledger"]["entries"]

    asker = _claimer("asker", "TD-0")
    offered = set()
    for e in marked:
        rec = RECORDS.get(e["id"])
        if rec and not rec["closed_at"]:
            continue  # an entry already in a stage is carried on, never offered afresh
        work = stage_work.entry_work(e["id"], PRS, held={7}, jobs={8})
        got = stage_read.Reading(
            entry="open", pickable=stage_read.pickable_on(e, "grind"), work=work, may_start=True, within_size=True
        )
        claim = ProgressEntry(ref=e["id"], status="claimed", source="declared", at=NOW.isoformat())
        if stage_acts.choose(rec, got) is not None and agent._lease_holder(asker, claim) is None:
            offered.add(e["id"])
    counted = {e["id"]: ledger.classify(e)["counts"] for e in marked}
    assert offered == {i for i, c in counted.items() if c in ("pickable", "design", "live-check")}
    assert offered == {"TD-5", "TD-11", "TD-13", "TD-15", "TD-16", "TD-17"}
    assert sorted(counted.values()).count("under-way") == len(entries) - len(offered)
    assert sum(ledger.counts(marked).values()) == len(entries)


async def test_before_the_cut_over_nothing_is_marked(agent, tmp_path, monkeypatch):
    from conftest import park_ticks

    await park_ticks(agent)
    agent._first_shape_off = False
    agent._stage_teams = {"grind": "r"}
    monkeypatch.setattr(agent, "_graph", lambda: {"ao-live": _claimer("live", "TD-1")})
    reading = {"ledger": {"entries": [entry("TD-1")]}}
    agent._mark_reading(str(tmp_path / "r"), reading)
    assert "taken" not in reading["ledger"]["entries"][0]
