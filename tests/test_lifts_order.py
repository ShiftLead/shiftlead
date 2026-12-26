"""A lifts PR left open an hour (design §4.4 *One left open is a session's after an hour*, *In a repo no team
services…*, TD-3509, TD-3632): the reading's stamps, the order, the job's kind, the Queue's one item and no Inbox
row, and the gate's two readers of the pin."""

import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from sessionorc import cadence, reports, sync, workorders
from sessionorc import queue as queue_mod
from shiftlead import stage_job, stage_merge
from shiftlead.ui import inbox
from shiftlead.ui import queue as ui_queue

NOW = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
AFTER = timedelta(hours=1)
BRANCH = "lifts/2026-11-05T0607Z"
LIFTS = [{"id": "TD-9", "gate": "until 2026-11-05"}, {"id": "TD-7", "gate": "event (x-merged)"}]


def _row(**over) -> dict:
    row = {
        "number": 5,
        "title": "ledger: gate sweep 2026-11-05 — 2 gates lifted",
        "url": "https://github.com/o/r/pull/5",
        "branch": BRANCH,
        "head": "a" * 40,
        "author": "me",
        "draft": False,
        "conflicting": False,
        "checks": "green",
        "failing": [],
        "lifts": LIFTS,
        "lifts_since": "2026-11-05T06:08:00+00:00",
    }
    return {**row, **over}


def test_a_lifts_head_is_read_whole_with_a_real_time_and_is_the_sweeps():
    assert reports.lifts_of(BRANCH) and reports.gate_head(BRANCH)
    for bad in ("lifts/2026-13-05T0607Z", "lifts/2026-11-05T2507Z", "lifts/2026-11-05", f"{BRANCH}-x", "lift/TD-1/x"):
        assert not reports.lifts_of(bad), bad


def test_the_reading_reads_the_body_once_a_head_and_stamps_it_an_hour_after_it_opened(monkeypatch):
    body = "words\r\n- lift: TD-9 until 2026-11-05 — date reached\r\n- lift: TD-7 event (x-merged) — o/r#5\r\n"
    ran: list = []

    def run(argv, **kw):
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, body, "")

    monkeypatch.setattr(reports.subprocess, "run", run)
    p = {"number": 5, "head": "a" * 40, "created": "2026-11-05T08:30:00+00:00"}
    reports._lifts_stamp("/r", p, {}, NOW, 5)
    assert p["lifts"] == LIFTS and "lifts_since" not in p, "no order in its first hour"
    later = {"number": 5, "head": "a" * 40, "created": p["created"]}
    reports._lifts_stamp("/r", later, p, NOW + AFTER, 5)
    assert later["lifts_since"] == p["created"] and len(ran) == 1, "the body is read once a head"


def test_it_is_one_order_of_its_own_whatever_its_checks_never_a_red_or_filing_one():
    entries = {"TD-9": "low", "TD-7": "medium"}
    for over in ({}, {"checks": "pending"}, {"checks": "red", "failing": ["cadence/precheck"]}):
        row = _row(filing=True, red_since="2026-11-01T00:00:00+00:00", held=["x"], **over)
        row["held_head"] = row["head"]
        orders, _, _ = workorders.red_prs([row], [], NOW, {}, AFTER, entries, filing_after=AFTER)
        [o] = orders
        assert o["lifts"] == LIFTS and o["priority"] == "Medium" and not o.get("filing") and not o.get("lift")
        assert o["context"].startswith("https://github.com/o/r/pull/5 · lifts 2 gates · ")
    assert workorders.red_prs([_row(lifts_since=None)], [], NOW, {}, AFTER)[0] == [], "nothing in its first hour"
    assert workorders.red_prs([_row(fork=True, outside="forked")], [], NOW, {}, AFTER)[0] == []


@pytest.mark.parametrize(
    "over,entry,want",
    [
        ({"checks": "red", "failing": ["cadence/precheck"]}, {"verdict": "refused", "why": "gates"},
         "cadence/precheck"),
        ({"conflicting": True}, {"verdict": "refused", "why": "gates"}, "conflicting"),
        ({}, {"verdict": "refused", "why": "gates"}, "the merge check refused it: gates"),
        ({}, {"verdict": "error", "why": "boom", "tries": 3}, "the merge check gave no answer: boom"),
        ({"checks": "green", "prechecked": True}, {"verdict": "", "why": "a precheck is running"},
         "review and merge it"),  # a wait's words outlive the wait
        ({"checks": "none", "prechecked": False}, {"verdict": "", "why": "a precheck is running", "tries": 1},
         "its precheck waits: a precheck is running"),
        ({}, {"verdict": "", "why": "boom", "tries": 1}, "the merge check gave no answer: boom"),
        ({}, {"verdict": "refused", "why": "gates", "head": "b" * 40}, "review and merge it"),
        ({}, None, "review and merge it"),
    ],
)  # fmt: skip
def test_why_it_is_open_is_the_first_that_holds(over, entry, want):
    entries = {} if entry is None else {BRANCH: {"head": "a" * 40, **entry}}
    [row] = workorders.mark_lifts([_row(**over)], entries)
    assert workorders.lifts_why(row) == want


def test_the_job_is_of_kind_lifts():
    orders, _, _ = workorders.red_prs([_row()], [], NOW, {}, AFTER)
    got = stage_job.pr_objects(orders, {}, {})
    assert got["pr-5"].kind == "lifts" and got["pr-5"].since == _row()["lifts_since"]


def _reading(**over) -> dict:
    orders, _, _ = workorders.red_prs([_row()], [], NOW, {}, AFTER)
    entries = [
        {"id": "TD-7", "gates": {"until": [], "events": [{"name": "x-merged", "why": ""}]}},
        {"id": "TD-9", "gates": {"until": ["2026-11-05"], "events": []}},
    ]
    r = {"name": "r", "root": "/r", "ledger": {"entries": entries}, "pr_orders": {"orders": orders}}
    return {**r, **over}


def test_the_row_holds_the_entries_still_gated_and_with_none_there_is_no_row():
    [row] = inbox.red_pr_rows({"/r": _reading()}, [], now=NOW)
    assert row["lifts_held"] == [queue_mod.qid("r", "TD-9"), queue_mod.qid("r", "TD-7")]
    assert "lifts 2h" in row["text"] and "review and merge it" in row["text"]
    r = _reading(ledger={"entries": [{"id": "TD-7", "gates": {"until": ["2026-12-01"], "events": []}}]})
    assert inbox.red_pr_rows({"/r": r}, [], now=NOW) == [], "lifted by another road, gated again or archived"


def _index(first: str) -> dict:
    """Two cards, `first`'s key ahead of the other's, drawn in different groups."""
    keys = {"TD-7": "1", "TD-9": "2"} if first == "TD-7" else {"TD-7": "2", "TD-9": "1"}
    cards = [
        {"id": queue_mod.qid("r", tid), "key": key, "top": {"qid": queue_mod.qid("r", tid)}, "rows": [], "group": group}
        for (tid, key), group in zip(keys.items(), ("up_next", "in_progress"), strict=True)
    ]
    return queue_mod.card_index({"cards": cards})


@pytest.mark.parametrize("first", ["TD-7", "TD-9"])
def test_the_item_is_on_the_card_first_by_key_and_names_the_others_and_moves_with_the_order(first):
    [row] = inbox.red_pr_rows({"/r": _reading()}, [], now=NOW)
    home = ui_queue.item_home(row, _index(first))
    assert (home["home"], home["on_card"], home["mentions"]) == ("queue", queue_mod.qid("r", first), []), (
        "no word on the other"
    )
    sections = {"needs": [{**row, **home}]}
    inbox.lifts_homed(sections)
    other = "TD-9" if first == "TD-7" else "TD-7"
    [drawn] = sections["needs"]
    assert f"also holds up {queue_mod.qid('r', other).partition('#')[2]}" in drawn["text"]


@pytest.mark.parametrize("index", [None, {}], ids=["no-queue", "empty"])
def test_with_no_card_it_is_drawn_and_counted_nowhere(index):
    [row] = inbox.red_pr_rows({"/r": _reading()}, [], now=NOW)
    sections = {"needs": [{**row, **ui_queue.item_home(row, index)}]}
    inbox.lifts_homed(sections)
    assert sections == {"needs": []}


def test_a_stuck_row_for_it_goes_to_its_items_card():
    [row] = inbox.red_pr_rows({"/r": _reading()}, [], now=NOW)
    home = ui_queue.item_home(row, _index("TD-7"))
    stuck = {"row": "stuck", "home": "inbox", "work": {"repo": "r", "pr": 5}}
    sections = {"needs": [{**row, **home}, stuck]}
    inbox.lifts_homed(sections)
    assert sections["needs"][1]["on_card"] == queue_mod.qid("r", "TD-7")


def test_an_unserved_repos_orders_are_the_persons(monkeypatch):
    orders, _, _ = workorders.red_prs([_row()], [], NOW, {}, AFTER)
    r = _reading(pr_orders={"orders": [], "person": orders}, seams={})
    monkeypatch.setattr(inbox.seams_mod, "unserved", lambda reading, **kw: ["no cadence"])
    [row] = inbox.red_pr_rows({"/r": r}, [], now=NOW)
    assert row["lifts_held"]


def test_the_merge_gate_gets_the_homes_host_file_and_only_where_given(monkeypatch, tmp_path):
    seen: list = []
    monkeypatch.setattr(cadence, "composes", lambda root: (False, None))
    monkeypatch.setattr(cadence, "check", lambda root, pr, timeout, **kw: seen.append(kw) or {"verdict": "fail"})
    stage_merge.gate_and_land("/r", host_config=tmp_path / "h.toml")[0](5, "a")
    stage_merge.gate_and_land("/r")[0](5, "a")
    assert seen == [{"host_config": tmp_path / "h.toml"}, {}]


def test_the_checks_argv_carries_the_host_file(monkeypatch, tmp_path):
    ran: list = []
    monkeypatch.setattr(cadence, "has_script", lambda root: True)
    monkeypatch.setattr(cadence, "pinned", lambda root: True)
    monkeypatch.setattr(cadence, "command", lambda root, *a: (["x", *a], None))

    def run(argv, **kw):
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 2, "", "")

    monkeypatch.setattr(cadence.subprocess, "run", run)
    cadence.check("/r", 5, host_config=tmp_path / "h")
    assert ran[0][-2:] == ["--host-config", str(tmp_path / "h")]


def test_a_pins_verdict_word_is_read_and_an_unreadable_script_is_no_answer(monkeypatch, tmp_path):
    monkeypatch.setattr(cadence, "tree", lambda root: (tmp_path, None))
    assert cadence.sweep_lifts("/r")[0] is None
    (tmp_path / "scripts").mkdir()
    script = tmp_path / "scripts" / cadence.GATE_SCRIPT
    script.write_text("older\n")
    assert cadence.sweep_lifts("/r") == (False, None)
    script.write_text('out["carve_out"] = "gate-sweep-lifts"\n')
    assert cadence.sweep_lifts("/r") == (True, None)


def test_a_reader_has_begun_on_a_cadence_review_comment_alone(monkeypatch):
    comments = [{"body": "looks fine to me"}]
    monkeypatch.setattr(sync, "_gh", lambda root, args, *a: (None, json.dumps({"comments": comments})))
    assert sync.reviewed("/r", 5) is False
    comments.append({"body": "cadence-review: SHIP · sonnet · code · 0 findings"})
    assert sync.reviewed("/r", 5) is True
    monkeypatch.setattr(sync, "_gh", lambda root, args, *a: ("no network", ""))
    assert sync.reviewed("/r", 5) is None
