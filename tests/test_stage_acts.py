"""Which one act the tick takes on a stage record (design §4.9c *The home acts only where no session will*, TD-2051)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from shiftlead.stage_acts import (
    NEVER_TOOK_AFTER,
    SILENT_AFTER,
    Holder,
    Reading,
    _offer_again,
    choose,
    closed_expired,
)
from shiftlead.stage_work import EntryWork
from shiftlead.stagerecord import OTHER, answer_move, new_record

GO = {"may_start": True, "within_size": True}


def rec(**over: Any) -> dict[str, Any]:
    return {**new_record("TD-7", "build-review", "build"), **over}


def held(**over: Any) -> dict[str, Any]:
    return rec(**{"holder": "build-td-7", "offers": 1, **over})


def named(act: Any) -> tuple[str, str] | None:
    return (act.name, act.case) if act else None


@pytest.mark.parametrize(
    ("record", "reading", "want"),
    [
        (held(), Reading(entry="archived"), ("reconcile", "close")),
        (held(), Reading(renumbered_to="TD-9"), ("reconcile", "renumbered")),
        (held(intent={"ask": "?"}), Reading(), ("reconcile", "land-intent")),
        # a live check's merge closes its record, ahead of an intent and whatever it waited on (TD-2120)
        (rec(pr=4, check_waits=4, intent={"ask": "?"}), Reading(pr_state="merged"), ("reconcile", "check-merged")),
        (
            rec(pr=4, check_waits=4, waits="person"),
            Reading(pr_state="merged", gate=True),
            ("reconcile", "check-merged"),
        ),
        (rec(pr=4, check_waits=4, waits="merging"), Reading(pr_state="merged"), ("reconcile", "check-merged")),
        (rec(pr=4, check_waits=4), Reading(entry="archived"), ("reconcile", "close")),
        (rec(pr=5, check_waits=4), Reading(pr_state="merged"), ("reconcile", "merged-entry-open")),
        (rec(pr=4, last_step=4), Reading(pr_state="merged"), ("reconcile", "check-merged")),
        (rec(pr=4, last_step=4, waits="merging"), Reading(pr_state="merged"), ("reconcile", "check-merged")),
        (rec(pr=4, last_step=4), Reading(entry="archived"), ("reconcile", "close")),
        (rec(pr=5, last_step=4), Reading(pr_state="merged"), ("reconcile", "merged-entry-open")),
        (rec(pr=4, check_waits=4, waits="merging"), Reading(pr_state="open"), ("reconcile", "merging")),
        (held(pr=4), Reading(pr_state="merged"), ("reconcile", "merged-entry-open")),
        (held(pr=4), Reading(pr_state="closed"), ("reconcile", "pr-closed")),
        (rec(pr=4), Reading(pr_state="merged", design=True, open_parts=2), ("reconcile", "wait-for-parts")),
        (rec(pr=4), Reading(pr_state="merged", design=True, had_parts=True), ("reconcile", "archive-design")),
        (rec(pr=4), Reading(pr_state="merged", design=True), ("reconcile", "merged-entry-open")),
        (rec(waits="merging"), Reading(), ("reconcile", "merging")),
        (held(), Reading(team_moved=True), ("reconcile", "team-moved")),
        (held(), Reading(stage_known=False), ("reconcile", "re-enter")),
        (held(moves=1), Reading(stage_known=False), ("reconcile", "stage-gone")),
        (held(), Reading(flow_current=False), ("reconcile", "rewrite-flow")),
        (held(), Reading(gate=True), ("reconcile", "mark-waiting")),
        (rec(waits="person"), Reading(), ("reconcile", "gate-again")),
        (rec(waits="merging", pr=4), Reading(pr_state="merged"), ("reconcile", "merged-entry-open")),
        (
            rec(waits="parts", pr=4),
            Reading(pr_state="merged", design=True, open_parts=1, team_moved=True),
            ("reconcile", "team-moved"),
        ),
        (
            rec(waits="parts", pr=4, moves=1),
            Reading(pr_state="merged", design=True, open_parts=1, stage_known=False),
            ("reconcile", "stage-gone"),
        ),
    ],
)
def test_reconciles_each_case(record: dict[str, Any], reading: Reading, want: tuple[str, str]) -> None:
    assert named(choose(record, reading)) == want


@pytest.mark.parametrize(
    ("record", "reading"),
    [
        (rec(waits="parts", pr=4), Reading(pr_state="merged", design=True, open_parts=1, **GO)),
        (rec(waits="parts", pr=4), Reading(pr_state="merged", design=True, had_parts=True, archive_open=True, **GO)),
        (rec(waits="merging"), Reading(merge_running=True, **GO)),
        (rec(waits="merging", pr=4), Reading(pr_state="merged", merge_running=True, **GO)),
        (rec(waits="merging", pr=4), Reading(pr_state="merged", design=True, open_parts=1, merge_running=True, **GO)),
        (rec(waits="merging", pr=4), Reading(entry="archived", pr_state="merged", merge_running=True, **GO)),
        (rec(waits="parts", pr=4), Reading(pr_state="merged", design=True, open_parts=1, gate=True, **GO)),
        (rec(waits="person", pr=4), Reading(pr_state="merged", gate=True, **GO)),
        (rec(waits="person", pr=4), Reading(pr_state="closed", gate=True, **GO)),
        (rec(waits="person"), Reading(stage_known=False, gate=True, **GO)),
    ],
)
def test_a_record_already_as_it_should_be_takes_no_act(record: dict[str, Any], reading: Reading) -> None:
    assert choose(record, reading) is None


def test_a_pass_takes_the_first_act_only() -> None:
    lost = Holder(ended=True)
    assert named(choose(held(pr=4), Reading(pr_state="merged", holder=lost, **GO))) == (
        "reconcile",
        "merged-entry-open",
    )
    assert named(choose(rec(waits="person"), Reading(gate=True, lifted="Go", **GO))) == ("answer", "")
    assert named(choose(rec(), Reading(nothing_to_read=True, **GO))) == ("pass", "")


def test_a_merged_entry_waiting_on_the_person_still_takes_their_answer() -> None:
    assert named(choose(rec(waits="person", pr=4), Reading(pr_state="merged", gate=True, lifted="Archive"))) == (
        "answer",
        "",
    )


def test_pass_needs_no_started_team() -> None:
    assert named(choose(rec(), Reading(nothing_to_read=True))) == ("pass", "")


@pytest.mark.parametrize(
    "holder",
    [
        Holder(ended=True),
        Holder(lease_lapsed=True),
        Holder(idle_for=SILENT_AFTER),
    ],
)
def test_a_lost_or_silent_holder_is_offered_again_then_goes_to_the_person(holder: Holder) -> None:
    first = choose(held(), Reading(holder=holder, **GO))
    assert first is not None and first.name == "offer-again" and first.counted
    assert named(choose(held(offers=2), Reading(holder=holder, **GO))) == ("offer-again", "to-person")


@pytest.mark.parametrize(
    "holder",
    [
        Holder(),
        Holder(idle_for=SILENT_AFTER - timedelta(seconds=1)),
        Holder(idle_for=SILENT_AFTER, waiting=True),
        Holder(idle_for=SILENT_AFTER, permission=True),
        Holder(idle_for=SILENT_AFTER, person=True),
        Holder(ended=True, person=True),
        Holder(idle_for=SILENT_AFTER, held=True),
        Holder(lease_lapsed=True, held=True),
        Holder(ended=True, stopped=True, held=True),
        Holder(idle_for=SILENT_AFTER, stopped=True, lease_lapsed=True),
    ],
)
def test_a_holder_neither_lost_nor_silent_keeps_its_entry(holder: Holder) -> None:
    assert choose(held(), Reading(holder=holder, **GO)) is None


def test_a_holder_ended_by_a_stop_spends_no_offer() -> None:
    stopped = Holder(ended=True, stopped=True)
    for offers in (1, 2):
        act = choose(held(offers=offers), Reading(holder=stopped, **GO))
        assert act is not None and (act.name, act.case, act.counted) == ("offer-again", "stopped", False)


@pytest.mark.parametrize("gate", [{"may_start": False, "within_size": True}, {"may_start": False}])
def test_the_acts_that_start_a_session_wait_for_the_team(gate: dict[str, bool]) -> None:
    assert choose(held(), Reading(holder=Holder(ended=True), **gate)) is None
    assert choose(rec(), Reading(**gate)) is None
    assert choose(None, Reading(pickable=True, **gate)) is None


def test_offer_stays_within_the_teams_size() -> None:
    assert choose(rec(), Reading(may_start=True)) is None
    assert named(choose(rec(), Reading(**GO))) == ("offer", "")


def test_a_pickable_entry_with_no_record_is_offered_with_its_work() -> None:
    pr = {"number": 4, "branch": "td7-x"}
    act = choose(None, Reading(pickable=True, work=EntryWork("take", pr), **GO))
    assert act is not None and act.name == "offer" and act.work == EntryWork("take", pr)


@pytest.mark.parametrize("state", ["wait", "unread"])
def test_an_entry_whose_work_waits_is_offered_to_nobody(state: Any) -> None:
    assert choose(None, Reading(pickable=True, work=EntryWork(state), **GO)) is None


def test_an_unpickable_entry_is_not_offered() -> None:
    assert choose(None, Reading(**GO)) is None


def test_a_closed_record_is_offered_afresh_only_when_reopened_and_pickable() -> None:
    closed = rec(closed_at="2026-11-01T00:00:00Z", pr=4)
    assert choose(closed, Reading(entry="archived", pickable=True, **GO)) is None
    assert choose(closed, Reading(**GO)) is None
    act = choose(closed, Reading(pickable=True, **GO))
    assert act is not None and act.name == "offer" and act.work == EntryWork("none")


def test_an_answer_maps_to_its_move() -> None:
    answers = {"Go": "build", "Hold: <note>": "design", OTHER: None}
    assert answer_move(answers, "Go") == ("build", "Go")
    assert answer_move(answers, "hold: not yet") == ("design", "hold: not yet")


@pytest.mark.parametrize("label", ["Nope", "Hold", "Something else: rework it"])
def test_a_label_not_in_the_map_is_something_else(label: str) -> None:
    answers = {"Go": "build", "Hold: <note>": "design", OTHER: "review"}
    assert answer_move(answers, label) == ("review", label)


def test_a_closed_record_is_removed_after_thirty_days() -> None:
    record = rec(closed_at="2026-10-24T00:00:00Z")
    assert not closed_expired(record, datetime(2026, 11, 22, 23, 59, tzinfo=UTC))
    assert closed_expired(record, datetime(2026, 11, 23, tzinfo=UTC))
    assert not closed_expired(rec(), datetime(2026, 11, 23, tzinfo=UTC))


# -- a start that never took (§4.9c act 4, TD-2642) -------------------------------------------------------------------

STUCK = Holder(never_took=True, at_composer=True, age=NEVER_TOOK_AFTER)


def took_no_turn(at: str = "2026-12-04T10:00:00Z") -> dict[str, Any]:
    return {"from": "build", "to": "build", "outcome": "lost", "by": "home", "reason": "never-took", "at": at}


def counted(act: Any) -> tuple[str, str, bool] | None:
    return (act.name, act.case, act.counted) if act else None


@pytest.mark.parametrize(
    "holder",
    [
        STUCK,
        Holder(ended=True, never_took=True),
        Holder(lease_lapsed=True, never_took=True),
        Holder(idle_for=SILENT_AFTER, never_took=True),
    ],
)
def test_a_start_that_never_took_is_offered_again_spending_no_offer_even_at_the_second(holder: Holder) -> None:
    for offers in (1, 2):
        act = choose(held(offers=offers), Reading(holder=holder, **GO))
        assert counted(act) == ("offer-again", "never-took", False)


def test_a_second_start_that_never_took_in_the_stage_counts_as_any_loss() -> None:
    once = held(entered_at="2026-12-04T09:00:00Z", history=[took_no_turn()])
    assert counted(choose(once, Reading(holder=STUCK, **GO))) == ("offer-again", "never-took", True)
    assert counted(choose(once, Reading(holder=Holder(ended=True, never_took=True), **GO))) == (
        "offer-again",
        "lost",
        True,
    )
    assert named(choose({**once, "offers": 2}, Reading(holder=STUCK, **GO))) == ("offer-again", "to-person")


def test_a_start_that_never_took_in_an_earlier_stage_leaves_this_stage_its_own() -> None:
    record = held(entered_at="2026-12-04T11:00:00Z", history=[took_no_turn("2026-12-04T10:00:00Z")])
    assert counted(choose(record, Reading(holder=STUCK, **GO))) == ("offer-again", "never-took", False)


@pytest.mark.parametrize(
    "holder",
    [
        Holder(never_took=True, at_composer=True, age=NEVER_TOOK_AFTER - timedelta(seconds=1)),
        Holder(never_took=True, age=NEVER_TOOK_AFTER),  # not at its composer: working
        Holder(never_took=True, at_composer=True, age=NEVER_TOOK_AFTER, waiting=True),
        Holder(never_took=True, at_composer=True, age=NEVER_TOOK_AFTER, permission=True),
        Holder(never_took=True, at_composer=True, age=NEVER_TOOK_AFTER, held=True),
        Holder(never_took=True, at_composer=True, age=NEVER_TOOK_AFTER, person=True),
        Holder(at_composer=True, age=NEVER_TOOK_AFTER),  # it took a turn
    ],
)
def test_a_start_not_stuck_keeps_its_entry(holder: Holder) -> None:
    assert choose(held(), Reading(holder=holder, **GO)) is None


def test_a_stuck_start_waits_for_the_team() -> None:
    assert choose(held(), Reading(holder=STUCK, within_size=True)) is None


@pytest.mark.parametrize("state", ["take", "wait"])
def test_a_record_naming_no_pull_request_takes_the_one_found(state):
    """TD-2643: reconcile writes a holder's open pull request on the record before any offer again."""
    work = EntryWork(state, {"number": 5, "branch": "build-td-7"})
    lost = Holder(ended=True)
    assert named(choose(held(), Reading(work=work, holder=lost, **GO))) == ("reconcile", "found-pr")


@pytest.mark.parametrize("state", ["none", "unread"])
def test_no_find_or_an_unread_one_writes_nothing(state):
    work = EntryWork(state, {"number": 5, "branch": "build-td-7"} if state == "unread" else None)
    assert choose(held(), Reading(work=work)) is None


def test_a_record_naming_its_pull_request_takes_no_other():
    work = EntryWork("take", {"number": 5, "branch": "build-td-7"})
    assert choose(held(pr=4, branch="b"), Reading(pr_state="open", work=work)) is None


# -- a decision already standing is adopted, never asked over (§4.9c, TD-3029) --

INTENT = {"person": "paul", "nonce": "n1", "ask": "?", "answers": {}}


def adopted(lifts: int = 0, **over: Any) -> dict[str, Any]:
    asked = {"nonce": "n1", "adopted": {"gate": "decision (paul)", "lifts": lifts}}
    return rec(waits="person", asked=asked, answers={OTHER: None}, **over)


@pytest.mark.parametrize(
    ("reading", "want"),
    [
        (Reading(gate=True), ("reconcile", "adopt-gate")),
        (Reading(gate=True, mark="n0"), ("reconcile", "adopt-gate")),
        (Reading(gate=True, mark="n1"), ("reconcile", "land-intent")),  # its own mark: a crash after the landing
        (Reading(), ("reconcile", "land-intent")),
    ],
)
def test_an_intent_meeting_a_decision_it_did_not_write_adopts_it(reading, want):
    assert named(choose(rec(intent=INTENT), reading)) == want


def test_a_refused_landing_rests_its_hour_and_is_tried_after_it():
    refused = rec(intent={**INTENT, "refused": {"why": "no", "at": "2026-12-08T00:00:00Z"}})
    assert choose(refused, Reading(landing_rests=True)) is None
    assert named(choose(refused, Reading())) == ("reconcile", "land-intent")
    assert named(choose(rec(intent=INTENT), Reading(landing_rests=True))) == ("reconcile", "land-intent")
    assert named(choose(refused, Reading(gate=True, landing_rests=True))) == ("reconcile", "adopt-gate")


def test_an_adopted_record_reads_only_a_lift_past_the_count_as_its_answer():
    assert choose(adopted(1), Reading(gate=True, lifts=1)) is None  # the gate stands: it waits
    assert named(choose(adopted(1), Reading(lifted="Go", lifts=1))) == ("reconcile", "gate-again")
    assert named(choose(adopted(1), Reading(lifted="B", lifts=3))) == ("answer", "")
    assert named(choose(adopted(1), Reading(lifted=None, lifts=2))) == ("reconcile", "gate-again")


@pytest.mark.parametrize("asked", ["adopted", "kept"])
@pytest.mark.parametrize(
    "reading",
    [
        Reading(pr_state="merged", design=True, open_parts=2, gate=True),
        Reading(pr_state="merged", design=True, had_parts=True, gate=True),
        Reading(pr_state="merged", gate=True),
        Reading(gate=True, work=EntryWork("take", {"number": 9, "branch": "b"})),
    ],
)
def test_a_wait_on_the_gate_is_moved_by_no_merge_and_no_found_pull_request(asked, reading):
    over = {"adopted": {"gate": "decision (paul)", "lifts": 0}} if asked == "adopted" else {"kept": True}
    record = rec(waits="person", pr=4, asked={"nonce": "n1", **over})
    assert choose(record, reading) is None


def test_a_design_released_to_its_parts_by_a_go_names_no_pull_request_and_archives_with_its_last():
    parts = rec(waits="parts")
    assert choose(parts, Reading(design=True, open_parts=1, had_parts=True)) is None
    assert named(choose(parts, Reading(design=True, had_parts=True))) == ("reconcile", "archive-design")
    assert choose(parts, Reading(design=True, had_parts=True, archive_open=True)) is None


# -- a kill counts no offer, once a stage (§4.9c act 4, TD-2819) ------------------------------------------------------

KILLED = Holder(ended=True, killed=True)


def killed_row(at: str = "2026-12-04T10:00:00Z") -> dict[str, Any]:
    return {"from": "build", "to": "build", "outcome": "lost", "by": "home", "reason": "killed", "at": at}


def test_a_first_kill_in_the_stage_keeps_offers_even_at_the_second() -> None:
    for offers in (1, 2):
        act = choose(held(offers=offers, entered_at="2026-12-04T09:00:00Z"), Reading(holder=KILLED, **GO))
        assert counted(act) == ("offer-again", "killed", False)


def test_a_first_kill_in_a_record_in_its_first_stage_is_free() -> None:
    assert counted(choose(held(), Reading(holder=KILLED, **GO))) == ("offer-again", "killed", False)


def test_a_second_kill_in_the_stage_counts_as_any_loss() -> None:
    once = held(entered_at="2026-12-04T09:00:00Z", history=[killed_row()])
    assert counted(choose(once, Reading(holder=KILLED, **GO))) == ("offer-again", "lost", True)
    assert named(choose({**once, "offers": 2}, Reading(holder=KILLED, **GO))) == ("offer-again", "to-person")


def test_a_kill_after_a_move_or_an_answer_into_the_stage_is_free_again() -> None:
    """`entered_at` is set at every move and every answer, so an earlier stay's kill row no longer counts."""
    record = held(offers=2, entered_at="2026-12-04T11:00:00Z", history=[killed_row("2026-12-04T10:00:00Z")])
    assert counted(choose(record, Reading(holder=KILLED, **GO))) == ("offer-again", "killed", False)


def test_a_kill_free_case_waits_for_the_team_and_a_stop_comes_first() -> None:
    assert choose(held(), Reading(holder=KILLED)) is None
    stopped = Holder(ended=True, killed=True, stopped=True)  # holder_on never reads both; a Stop wins
    assert counted(choose(held(), Reading(holder=stopped, **GO))) == ("offer-again", "stopped", False)


def test_a_killed_holder_that_is_held_is_no_free_offer() -> None:
    """A suspended or moving record (`held`) is not `lost`: it waits with its entry, never offered again free (TD-3069).
    `choose` never reaches the guard for one (its gate returns None first), so `_offer_again` is called directly."""
    killed_held = Holder(ended=True, killed=True, held=True)
    assert choose(held(), Reading(holder=killed_held, **GO)) is None
    act = _offer_again(held(), killed_held, Reading(holder=killed_held, **GO))
    assert counted(act) != ("offer-again", "killed", False)
    assert counted(act) == ("offer-again", "never-took", True)


def test_a_kill_spends_no_never_took_and_a_never_took_spends_no_kill() -> None:
    both = Holder(ended=True, killed=True, never_took=True)
    assert counted(choose(held(), Reading(holder=both, **GO))) == ("offer-again", "killed", False)
    killed_once = held(entered_at="2026-12-04T09:00:00Z", history=[killed_row()])
    assert counted(choose(killed_once, Reading(holder=both, **GO))) == ("offer-again", "never-took", False)
    took_once = held(entered_at="2026-12-04T09:00:00Z", history=[took_no_turn()])
    assert counted(choose(took_once, Reading(holder=KILLED, **GO))) == ("offer-again", "killed", False)


# -- an entry that waits is offered no session (§4.9c, TD-3763) -----------------------------------------------


@pytest.mark.parametrize("nothing_to_read", [False, True], ids=["offer", "pass"])
def test_a_record_with_no_holder_whose_entry_waits_takes_no_act(nothing_to_read: bool) -> None:
    waiting = Reading(**GO, entry_waits=True, nothing_to_read=nothing_to_read)
    assert choose(rec(), waiting) is None
    after = Reading(**GO, nothing_to_read=nothing_to_read)
    assert named(choose(rec(), after)) == (("pass" if nothing_to_read else "offer"), "")


def test_a_wait_stops_no_other_act_on_a_record() -> None:
    assert named(choose(held(), Reading(**GO, entry_waits=True, holder=Holder(ended=True)))) == ("offer-again", "lost")
    assert choose(held(), Reading(**GO, entry_waits=True, holder=Holder())) is None  # at work: left alone
    marked = Reading(**GO, entry_waits=True, gate=True)
    assert named(choose(rec(), marked)) == ("reconcile", "mark-waiting")
    merging = rec(waits="merging", pr=4)
    assert named(choose(merging, Reading(entry_waits=True, pr_state="open"))) == ("reconcile", "merging")
