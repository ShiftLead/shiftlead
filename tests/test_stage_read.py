"""What the home reads of an entry's Log for a stage record (design §4.9c act 2, TD-2051)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from sessionorc import board, ledgerboard
from sessionorc.agent_common import _parse
from sessionorc.client import LocalClient
from sessionorc.models import MailEntry, Pending, ProgressEntry, Session
from shiftlead.stage_acts import Holder
from shiftlead.stage_read import (
    EntryAnswer,
    EntryFacts,
    EntryFlow,
    EntryForge,
    EntryLedger,
    answer_on,
    carried_on,
    flow_on,
    forge_on,
    held_on,
    holder_on,
    index_ledger,
    ledger_on,
    nothing_to_read_on,
    pickable_on,
    reading_on,
    renumbered_on,
    rows_for,
    team_moved_on,
)
from shiftlead.stagerecord import new_record

HEAD = "## TD-7: An entry\n\n**Priority:** Low\n**Status:** Open\n"
ASKED = "- 2026-11-20: asked by the stage record: n1\n"
LIFT = '- 2026-11-21: gate lifted: decision (paul) — by paul; answer "Polish it"\n'
OVERRIDE = "- 2026-11-21: gate lifted: decision (paul) — by shiftlead; override: its entry moved to another team\n"


def entry(*log: str, blocked: str = "") -> str:
    gate = f"**Blocked by:** {blocked}\n" if blocked else ""
    return f"{HEAD}{gate}\n**Why:** Because.\n\n**Log:**\n{''.join(log)}"


def test_a_standing_gate_has_no_answer_even_after_an_earlier_lift():
    assert answer_on(entry(ASKED, LIFT, blocked="decision (paul)"), "paul") == EntryAnswer(True, None, None, "n1", 1)


def test_an_answer_names_the_question_it_lifted():
    assert answer_on(entry(ASKED, LIFT), "paul") == EntryAnswer(False, "Polish it", "n1", "n1", 1)


def test_a_lift_with_no_question_of_the_records_has_no_mark():
    assert answer_on(entry(LIFT), "paul") == EntryAnswer(False, "Polish it", None, None, 1)


def test_an_override_is_no_answer():
    assert answer_on(entry(ASKED, LIFT, OVERRIDE), "paul") == EntryAnswer(False, None, None, "n1", 2)


def test_a_newer_question_leaves_the_earlier_answer_behind():
    newer = "- 2026-11-22: asked by the stage record: n2\n"
    assert answer_on(entry(ASKED, LIFT, newer), "paul") == EntryAnswer(False, None, None, "n2", 1)


def test_another_persons_lift_is_not_this_gates():
    other = LIFT.replace("(paul)", "(sam)").replace("by paul", "by sam")
    assert answer_on(entry(ASKED, other), "paul") == EntryAnswer(False, None, None, "n1", 0)


def test_a_note_quoting_a_mark_is_no_question():
    quoted = "- 2026-11-22: the Log's line asked by the stage record: n2 was checked\n"
    assert answer_on(entry(ASKED, LIFT, quoted), "paul") == EntryAnswer(False, "Polish it", "n1", "n1", 1)


def lift(label: str | None) -> str:
    said = f'answer "{label}"' if label is not None else "override: by hand"
    return f"- 2026-11-23: gate lifted: decision (paul) — by paul; {said}\n"


def test_a_standing_gate_still_reads_its_mark_and_counts_its_lifts():
    """TD-3029: what an adoption reads with the gate standing — the Log's last mark and its lifts so far."""
    got = answer_on(entry(ASKED, LIFT, lift(None), blocked="decision (paul)"), "paul")
    assert (got.gate, got.lifted, got.mark, got.lifts) == (True, None, "n1", 2)
    assert answer_on(entry(blocked="decision (paul)"), "paul") == EntryAnswer(True, None, None, None, 0, False)


@pytest.mark.parametrize(
    ("label", "go"),
    [("Go", True), ("go ahead", True), ("Yes (default)", True), ("Yes", True), ("B", False), ("Polish it", False)],
)
def test_a_go_is_the_last_lift_labelled_as_the_presses_that_give_a_design_its_go(label, go):
    got = answer_on(entry(lift(label)), "paul")
    assert (got.lifted, got.lifts, got.go) == (label, 1, go)


def test_a_go_followed_by_an_override_is_no_go():
    assert not answer_on(entry(lift("Go"), lift(None)), "paul").go


def test_an_entry_with_no_log_has_no_answer():
    assert answer_on(f"{HEAD}\n**Why:** Because.\n", "paul") == EntryAnswer(False, None, None)


@pytest.mark.parametrize("text", ["", "not an entry"])
def test_an_unreadable_entry_is_no_reading_rather_than_no_gate(text):
    with pytest.raises(ledgerboard.Refused):
        answer_on(text, "paul")


# -- what became of a record's holder (§4.9c act 4) ------------------------------------------------------------------

NOW = datetime(2026, 11, 23, 18, 0, tzinfo=UTC)


def ago(**delta) -> str:
    return (NOW - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def session(*, claimed=timedelta(hours=1), **fields) -> Session:
    base = {"state": "idle", "unattended": True, "created": ago(hours=3), "turn_at": ago(minutes=5)}
    base["since"] = fields.get("turn_at", base["turn_at"])  # idle since its last turn ended
    s = Session(id="build-td-7", name="build-td-7", kind="agent", adapter="claude-code", dir="/r", **{**base, **fields})
    if claimed is not None:
        s.progress = [ProgressEntry(ref="TD-7", at=(NOW - claimed).strftime("%Y-%m-%dT%H:%M:%SZ"))]
    return s


def test_a_session_with_no_record_is_lost():
    assert holder_on(None, "TD-7", NOW).lost


def test_a_working_holder_is_neither_lost_nor_silent():
    h = holder_on(session(), "TD-7", NOW)
    assert not h.lost and not h.silent and h.idle_for == timedelta(minutes=5)


def test_an_exited_holder_is_lost():
    assert holder_on(session(state="exited"), "TD-7", NOW).lost


def test_a_claim_past_its_lease_is_lost_and_a_renewed_one_is_not():
    assert holder_on(session(claimed=timedelta(hours=13)), "TD-7", NOW).lost
    s = session(claimed=timedelta(hours=13))
    s.progress.append(ProgressEntry(ref="TD-7", at=ago(hours=1)))
    assert not holder_on(s, "TD-7", NOW).lost


def test_a_claim_released_or_on_another_entry_is_no_lapsed_lease():
    s = session(claimed=None)
    s.progress = [
        ProgressEntry(ref="TD-7", status="done", at=ago(hours=13)),
        ProgressEntry(ref="TD-8", at=ago(hours=13)),
    ]
    assert not holder_on(s, "TD-7", NOW).lease_lapsed


def test_a_derived_claim_has_no_clock():
    s = session(claimed=None)
    s.progress = [ProgressEntry(ref="TD-7", at=ago(hours=13), source="derived")]
    assert not holder_on(s, "TD-7", NOW).lease_lapsed


def test_two_hours_with_no_turn_is_silent():
    assert holder_on(session(turn_at=ago(hours=2)), "TD-7", NOW).silent
    assert not holder_on(session(turn_at=ago(hours=1, minutes=59)), "TD-7", NOW).silent


def test_work_inside_a_long_turn_keeps_a_holder_from_silent():
    assert not holder_on(session(state="working", turn_at=ago(hours=5), work_at=ago(minutes=1)), "TD-7", NOW).silent


@pytest.mark.parametrize(
    "fields",
    [
        {"pending": Pending(kind="permission", text="run it?")},
        {"pending": Pending(kind="question", text="which?")},
        {"tool_open_at": ago(hours=3)},
        {"subagents": 1, "subagent_at": ago(minutes=1)},
    ],
)
def test_a_holder_waiting_on_something_of_its_own_is_never_silent(fields):
    assert not holder_on(session(turn_at=ago(hours=3), **fields), "TD-7", NOW).silent


def test_an_open_ask_keeps_a_holder_from_silent():
    assert not holder_on(session(turn_at=ago(hours=3)), "TD-7", NOW, open_ask=True).silent


def test_a_taken_over_holder_is_never_silent_but_is_lost_once_it_ends():
    assert not holder_on(session(unattended=False, turn_at=ago(hours=3)), "TD-7", NOW).silent
    assert holder_on(session(unattended=False, state="exited"), "TD-7", NOW).lost


@pytest.mark.parametrize(
    "fields",
    [
        {"state": "limited"},
        {"state": "unreachable"},
        {"gated": {"sent_at": "x"}},
        {"stop_held": {"by": "person", "at": "x", "team": "t"}},
        {"wrapup_at": "2026-11-23T17:00:00Z"},
        {"wrapup_sent_at": "2026-11-23T17:00:00Z"},  # a stop time's wrap-up (TD-3176)
        {"wind_down": {"by": "person", "at": "x"}},
        {"suspended": {"at": "x", "by": "person", "why": "alarm"}},
    ],
)
def test_a_holder_held_by_the_person_or_the_home_is_neither_lost_nor_silent(fields):
    h = holder_on(session(claimed=timedelta(hours=13), turn_at=ago(hours=3), **fields), "TD-7", NOW)
    assert h.held and not h.lost and not h.silent


def test_a_stop_spends_no_offer():
    s = session(state="exited", ended={"how": "kill", "by": "person", "at": ago(minutes=1)})
    h = holder_on(s, "TD-7", NOW)
    assert h.ended_by_stop and not h.lost


def test_a_clock_ahead_of_the_home_reads_as_no_idle_time():
    assert holder_on(session(turn_at=ago(minutes=-5), created=ago(minutes=-5)), "TD-7", NOW).idle_for == timedelta(0)


def test_an_index_answers_as_the_texts_do_for_every_entry():
    """TD-2576: one parse for a pass's entries, the same reading for each."""
    text = (
        led("TD-7", "**Kind:** design-first")
        + led("TD-8", "**Part of:** TD-7")
        + led("TD-9", "**Part of:** TD-007 the first")
        + led("TD-10", "**Kind:** live-check #4553")
        + led("TD-11", "**Part of:** TD-11")  # itself
        + led("TD-12", "**Part of:** TD-1, TD-2")  # two: no parent
        + led("TD-13", "**Part of:** other#TD-7")
    )
    archive = led("TD-5", "**Part of:** TD-7") + led("TD-6") + led("TD-4", "**Part of:** TD-10")
    index = index_ledger(text, archive)
    for n in range(1, 15):
        assert ledger_on(f"TD-{n}", "", None, index) == ledger_on(f"TD-{n}", text, archive), n
    assert ledger_on("TD-7", "", None, index) == EntryLedger("open", True, 2, True)
    assert ledger_on("TD-11", "", None, index) == EntryLedger("open")


def test_a_bare_holder_defaults_are_the_dataclass_ones():
    rest = NOW - timedelta(minutes=5)
    want = Holder(idle_for=timedelta(minutes=5), at_composer=True, age=timedelta(hours=3), rest=rest)
    assert holder_on(session(), "TD-7", NOW) == want


def test_a_tool_open_past_its_ceiling_no_longer_keeps_a_holder_from_silent():
    assert holder_on(session(turn_at=ago(hours=4), tool_open_at=ago(hours=3, minutes=1)), "TD-7", NOW).silent


def test_a_time_with_no_zone_reads_as_utc():
    s = session(claimed=None, turn_at="2026-11-23T17:55:00")
    s.progress = [ProgressEntry(ref="TD-7", at="2026-11-23T17:00:00")]
    h = holder_on(s, "TD-7", NOW)
    assert h.idle_for == timedelta(minutes=5) and not h.lease_lapsed


def led(tid: str, *fields: str) -> str:
    return "\n".join(
        [f"## {tid}: An entry", "", "**Priority:** Low", "**Status:** Open", *fields, "", "**Why:** It.", ""]
    )


def test_an_open_entry_that_is_no_design():
    assert ledger_on("TD-7", led("TD-7", "**Kind:** build"), "") == EntryLedger("open")


def test_a_live_check_is_read_as_one_whatever_build_its_kind_names():
    assert ledger_on("TD-7", led("TD-7", "**Kind:** live-check #4553"), "") == EntryLedger("open", live_check=True)


def test_an_archived_entry_reads_archived_by_its_number():
    assert ledger_on("TD-7", led("TD-8"), led("TD-007")) == EntryLedger("archived")


def test_an_entry_in_neither_has_no_reading():
    assert ledger_on("TD-7", led("TD-8"), None) is None


def test_a_design_counts_its_open_parts_and_knows_it_had_parts():
    text = led("TD-7", "**Kind:** design-first") + led("TD-8", "**Part of:** TD-007") + led("TD-9", "**Part of:** TD-7")
    assert ledger_on("TD-7", text, led("TD-5", "**Part of:** TD-7")) == EntryLedger("open", True, 2, True)


def test_a_design_whose_parts_are_all_archived_had_parts():
    text = led("TD-7", "**Kind:** design-first")
    assert ledger_on("TD-7", text, led("TD-5", "**Part of:** TD-7 the first")) == EntryLedger("open", True, 0, True)


def test_a_design_with_no_parts_had_none():
    text = led("TD-7", "**Kind:** design-first") + led("TD-8", "**Part of:** TD-70")
    assert ledger_on("TD-7", text, led("TD-5")) == EntryLedger("open", True, 0, False)


def git(root, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", "-C", str(root), *who, *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "docs/ledger/archive").mkdir(parents=True)
    (tmp_path / "docs/ledger/TD-7.md").write_text(
        led("TD-7", "**Kind:** build") + "A body long enough to be alike.\n" * 9
    )
    (tmp_path / "docs/ledger/TD-8.md").write_text("## TD-8: Another\n\n**Status:** Open\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "first")
    return tmp_path


def test_a_renumbered_entry_names_its_new_id(repo):
    git(repo, "mv", "docs/ledger/TD-7.md", "docs/ledger/TD-12.md")
    git(repo, "commit", "-qm", "renumber")
    assert renumbered_on(repo, "main", "docs/ledger", "TD-7") == "TD-12"


def test_a_file_deleted_outright_was_not_renumbered(repo):
    git(repo, "rm", "-q", "docs/ledger/TD-7.md")
    git(repo, "commit", "-qm", "gone")
    assert renumbered_on(repo, "main", "docs/ledger", "TD-7") is None


def test_a_move_into_the_archive_is_no_renumbering(repo):
    git(repo, "mv", "docs/ledger/TD-7.md", "docs/ledger/archive/TD-7.md")
    git(repo, "commit", "-qm", "archive")
    assert renumbered_on(repo, "main", "docs/ledger", "TD-7") is None


def test_an_entry_never_removed_was_not_renumbered(repo):
    assert renumbered_on(repo, "main", "docs/ledger", "TD-7") is None


def test_a_ref_git_cannot_read_is_no_reading(repo):
    assert renumbered_on(repo, "no-such-ref", "docs/ledger", "TD-7") is None


# -- the forge ----------------------------------------------------------------------------------------------------


def pr_row(number: int, state: str = "open", head: str = "abc", title: str = "work") -> dict:
    return {"number": number, "state": state, "head": head, "title": title}


def test_an_open_pull_request_carries_its_head():
    assert forge_on("TD-7", 4, [pr_row(4)]) == EntryForge("open", "abc")


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_a_finished_pull_request_has_no_head_to_carry(state):
    assert forge_on("TD-7", 4, [pr_row(4, state)]) == EntryForge(state, None)


def test_an_open_row_with_no_head_reads_as_none():
    assert forge_on("TD-7", 4, [pr_row(4, head="")]) == EntryForge("open", None)


@pytest.mark.parametrize("rows", [[], [pr_row(5)], [pr_row(4, "unknown")]])
def test_a_pull_request_not_read_is_no_reading_rather_than_gone(rows):
    assert forge_on("TD-7", 4, rows) is None


def test_a_record_with_no_pull_request_is_a_reading():
    assert forge_on("TD-7", None, [pr_row(5)]) == EntryForge()


def test_the_homes_open_archive_pull_request_is_seen():
    row = pr_row(9, title=board.archive_subject("TD-7"))
    assert forge_on("TD-7", None, [row]).archive_open
    assert forge_on("TD-7", 4, [pr_row(4, "merged"), row]) == EntryForge("merged", None, True)


@pytest.mark.parametrize(
    "row",
    [pr_row(9, "merged", title=board.archive_subject("TD-7")), pr_row(9, title=board.archive_subject("TD-70"))],
)
def test_a_finished_or_another_entrys_archive_pull_request_is_not_this_ones(row):
    assert not forge_on("TD-7", None, [row]).archive_open


FLOW = {"name": "f", "stages": [{"name": "Build", "does": "build"}, {"name": "Second read", "does": "review"}]}


def test_a_record_in_a_stage_of_its_flow_is_known_and_current():
    assert flow_on({"flow": "f", "stage": "second-read"}, FLOW) == EntryFlow(True, True)


def test_a_stage_the_copy_lacks_is_not_known():
    assert not flow_on({"flow": "f", "stage": "gone"}, FLOW).stage_known


def test_a_record_written_under_another_flow_is_not_current():
    assert flow_on({"flow": "old", "stage": "build"}, FLOW) == EntryFlow(True, False)


def test_a_key_the_flow_it_was_written_under_had_as_another_kind_is_not_known():
    was = {"name": "old", "stages": [{"name": "Build", "does": "review"}]}
    assert not flow_on({"flow": "old", "stage": "build"}, FLOW, was).stage_known


def test_a_key_of_one_kind_in_both_flows_is_known():
    was = {"name": "old", "stages": [{"name": "Build", "does": "build"}]}
    assert flow_on({"flow": "old", "stage": "build"}, FLOW, was).stage_known


@pytest.mark.parametrize(
    "team, named, moved",
    [("a", "b", True), ("a", "B", True), ("a", "a", False), ("a", "A", False), ("a", None, False), (None, "b", False)],
)
def test_a_team_line_moves_an_entry_only_to_another_team_of_the_repo(team, named, moved):
    assert team_moved_on(team, named, ["a", "b"]) is moved


def test_a_team_line_naming_no_team_of_the_repo_moves_nothing():
    assert not team_moved_on("a", "stale", ["a", "b"])


CLOSED = {"closed_at": "2026-11-20T10:00:00Z", "carried": {"branch": "td7-x", "pr": 4}}


def test_a_carried_pull_request_still_open_is_live():
    assert carried_on(CLOSED, entry(), [pr_row(4)], [])


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_a_carried_pull_request_that_ended_is_not_live_even_with_its_branch_pushed(state):
    assert not carried_on(CLOSED, entry(), [pr_row(4, state)], ["td7-x"])


def test_a_carried_branch_still_pushed_is_live_where_the_rows_lack_its_pull_request():
    assert carried_on(CLOSED, entry(), [], ["td7-x"])
    assert not carried_on(CLOSED, entry(), [], ["other"])


@pytest.mark.parametrize(
    "line",
    ["- 2026-11-20: reopened — again\n", "- 2026-11-22: reopened — again\n", "- 2026-11-21: archived: Resolved — x\n"],
)
def test_an_entry_archived_or_reopened_since_the_move_carries_nothing(line):
    assert not carried_on(CLOSED, entry(line), [pr_row(4)], ["td7-x"])


def test_a_reopen_before_the_move_does_not_count():
    assert carried_on(CLOSED, entry("- 2026-11-19: reopened — earlier\n"), [pr_row(4)], [])


@pytest.mark.parametrize("record", [{"closed_at": "2026-11-20T10:00:00Z"}, {"carried": {"branch": "b", "pr": 4}}])
def test_a_record_with_nothing_carried_or_not_closed_carries_nothing(record):
    assert not carried_on(record, entry(), [pr_row(4)], ["b"])


ONLY = {
    "stages": [{"name": "Build", "does": "build"}, {"name": "Read", "does": "review", "only-when": "protected-files"}]
}
AT_READ = {"stage": "read"}
GLOBS = ["src/sessionorc/**", "docs/briefs/**"]


def test_a_pull_request_touching_no_protected_file_has_nothing_to_read():
    assert nothing_to_read_on(AT_READ, ONLY, "h1", "h1", ["src/shiftlead/x.py"], GLOBS)


def test_a_pull_request_touching_a_protected_file_is_read():
    assert not nothing_to_read_on(AT_READ, ONLY, "h1", "h1", ["a.py", "src/sessionorc/deep/x.py"], GLOBS)


def test_a_rename_out_of_a_protected_path_is_read_by_its_old_name():
    assert not nothing_to_read_on(AT_READ, ONLY, "h1", "h1", ["src/shiftlead/x.py", "src/sessionorc/x.py"], GLOBS)


def test_a_repo_read_to_have_no_protected_files_has_nothing_to_read():
    assert nothing_to_read_on(AT_READ, ONLY, "h1", "h1", ["a.py"], [])


@pytest.mark.parametrize(
    "head, read_at, files, protected",
    [
        ("h2", "h1", ["a.py"], GLOBS),  # pushed since the read
        (None, None, ["a.py"], GLOBS),
        ("h1", None, ["a.py"], GLOBS),
        ("h1", "h1", None, GLOBS),  # the files could not be read
        ("h1", "h1", [], GLOBS),  # an empty list proves nothing
        ("h1", "h1", ["a.py"], None),  # the protected files could not be read
    ],
)
def test_no_whole_reading_at_the_head_keeps_the_review(head, read_at, files, protected):
    assert not nothing_to_read_on(AT_READ, ONLY, head, read_at, files, protected)


@pytest.mark.parametrize("stage", ["build", "gone"])
def test_a_stage_that_is_not_only_when_is_never_passed(stage):
    assert not nothing_to_read_on({"stage": stage}, ONLY, "h1", "h1", ["a.py"], GLOBS)


def open_entry(**over):
    return {"id": "TD-7", "kind": "build", "owner": "grinder", "pickable": "yes", "team": "", **over}


@pytest.mark.parametrize("kind", ["", "build", "live-check", "design-first"])
def test_an_entry_a_flow_has_a_way_in_for_is_pickable(kind):
    assert pickable_on(open_entry(kind=kind), "ao-grind")


@pytest.mark.parametrize(
    "over",
    [
        {"pickable": "no"},
        {"kind": "live-check", "pickable": "no"},  # its event (live) gate stands
        {"kind": "live-check", "owner": "paul"},
        {"kind": "evaluation"},
        {"owner": "Paul"},
        {"owner": "person"},
        {"owner": "anchor"},
        {"settling": True},
        {"waiting": {"until": "2026-12-01"}},
        {"needs_team": True},
        {"team": "other"},
        {"work_order": True},
    ],
)
def test_an_entry_no_lane_of_the_team_would_take_is_not_pickable(over):
    assert not pickable_on(open_entry(**over), "ao-grind")


def test_an_entry_naming_the_team_in_another_case_is_pickable():
    assert pickable_on(open_entry(team="AO-Grind"), "ao-grind")


def live_record(**over):
    return Session(
        **{"id": "s1", "name": "s1", "dir": "/r", "kind": "agent", "adapter": "claude-code", "state": "working", **over}
    )


def test_a_pull_request_a_live_claim_or_checkout_holds_is_held():
    prs = [
        {"number": 1, "state": "open", "branch": "td1-a"},
        {"number": 2, "state": "open", "branch": "td2-b"},
        {"number": 3, "state": "open", "branch": "td3-c"},
    ]
    claim = ProgressEntry(ref="TD-1", status="claimed", review_pr=1)
    records = [live_record(progress=[claim]), live_record(id="s2", name="s2", git={"branch": "td2-b"})]
    assert held_on(prs, records) == {1, 2}


def test_an_ended_session_and_a_closed_pull_request_hold_nothing():
    claim = ProgressEntry(ref="pr:1", status="claimed")
    assert held_on([{"number": 1, "state": "open"}], [live_record(state="exited", progress=[claim])]) == frozenset()
    assert held_on([{"number": 1, "state": "closed"}], [live_record(progress=[claim])]) == frozenset()


READ_AT = datetime(2026, 11, 23, 12, tzinfo=UTC)
ONE_STAGE = {"name": "f", "stages": [{"name": "build", "does": "build"}]}
LIVE = {"stage": "build", "flow": "f", "team": "t", "pr": 7, "holder": "s1"}


def facts(**over) -> EntryFacts:
    base = {
        "tid": "TD-9",
        "person": "paul",
        "team": "t",
        "now": READ_AT,
        "doc": ONE_STAGE,
        "ledger": EntryLedger("open"),
    }
    return EntryFacts(**{"text": entry(), **base, **over})


def test_a_renumbered_entry_reads_only_its_new_id():
    got = reading_on(LIVE, facts(ledger=None, renumbered_to="TD-10", merge_running=True))
    assert (got.renumbered_to, got.merge_running) == ("TD-10", True)


def test_an_entry_in_neither_file_is_no_reading():
    assert reading_on(LIVE, facts(ledger=None)) is None


def test_an_archived_entry_needs_no_forge_row():
    assert reading_on(LIVE, facts(ledger=EntryLedger("archived"), rows=())).entry == "archived"


@pytest.mark.parametrize("text", [None, "not an entry"])
def test_a_missing_or_unreadable_text_is_no_reading(text):
    assert reading_on(LIVE, facts(text=text, rows=({"number": 7, "state": "open"},))) is None


def test_a_record_whose_pull_request_the_rows_lack_is_no_reading():
    assert reading_on(LIVE, facts(rows=())) is None


def test_a_live_record_reads_its_pull_request_flow_and_holder():
    rows = ({"number": 7, "state": "open", "head": "abc"},)
    got = reading_on(LIVE, facts(rows=rows, session=None, named="other", teams=("t", "other")))
    assert (got.pr_state, got.head, got.team_moved, got.stage_known, got.flow_current) == (
        "open",
        "abc",
        True,
        True,
        True,
    )
    assert got.holder == Holder(ended=True)


def test_a_record_with_no_holder_reads_none():
    rows = ({"number": 7, "state": "open", "head": "abc"},)
    assert reading_on({**LIVE, "holder": None}, facts(rows=rows)).holder is None


def test_a_closed_record_does_not_ask_the_forge_for_its_old_pull_request():
    closed = {**LIVE, "closed_at": "2026-11-20T00:00:00Z", "holder": None}
    got = reading_on(closed, facts(rows=()))
    assert got is not None and got.pr_state is None


def test_an_entry_with_no_record_reads_its_work_and_pickable():
    row = {"number": 8, "state": "open", "branch": "td9-x", "head": "h", "filing_head": "h", "filing": False}
    got = reading_on(None, facts(rows=(row,), held={8}, entry=open_entry()))
    assert got.work.state == "wait" and got.pickable is True


def test_a_live_record_naming_no_pull_request_reads_the_forges_find():
    """TD-2643: a holder that opened its pull request before its stage ended is found by the branch's match."""
    row = {"number": 8, "state": "open", "branch": "build-td-9", "head": "h", "filing_head": "h", "filing": False}
    got = reading_on({**LIVE, "pr": None}, facts(rows=(row,), held={8}))
    assert got.work.state == "wait" and got.work.pr["number"] == 8


def test_a_live_record_naming_its_pull_request_reads_no_find():
    rows = ({"number": 7, "state": "open", "head": "abc", "branch": "build-td-9"},)
    assert reading_on(LIVE, facts(rows=rows)).work.state == "none"


# -- the rows the forge reading is given -----------------------------------------------------------------------------


def test_the_later_read_comes_first_so_a_stale_open_row_never_hides_a_merge():
    rows = rows_for([[pr_row(4, "merged")], [pr_row(4), pr_row(5)]], [4], lambda n: pytest.fail(f"read {n}"))
    assert [(r["number"], r["state"]) for r in rows] == [(4, "merged"), (5, "open")]
    assert forge_on("TD-7", 4, rows) == EntryForge("merged", None)


def test_a_record_s_pull_request_outside_the_rows_is_read_by_its_number():
    asked = []
    rows = rows_for([[pr_row(5)]], [4, 4, 5], lambda n: asked.append(n) or pr_row(n, "merged"))
    assert asked == [4]
    assert forge_on("TD-7", 4, rows) == EntryForge("merged", None)


def test_a_pull_request_that_cannot_be_read_is_no_reading_of_its_entry():
    assert forge_on("TD-7", 4, rows_for([[pr_row(5)]], [4], lambda _n: None)) is None


# -- a start that never took (§4.9c act 4, TD-2642) -------------------------------------------------------------------


def briefed(**fields) -> Session:
    """A session a hook reached, its brief typed twenty minutes ago, at its composer since."""
    base = {"created": ago(minutes=21), "hook_seen_at": ago(minutes=21), "first_prompt_sent_at": ago(minutes=20)}
    return session(claimed=None, **{**base, **fields})


def test_a_brief_typed_with_no_work_after_it_never_took_and_is_stuck_at_its_composer():
    h = holder_on(briefed(work_at=ago(minutes=21)), "TD-7", NOW)
    assert h.never_took and h.stuck and not h.lost and not h.silent


def test_a_brief_never_typed_never_took():
    assert holder_on(briefed(first_prompt_sent_at=None, first_prompt_error="prompt-stuck"), "TD-7", NOW).stuck


def test_work_after_the_brief_is_a_turn_taken():
    h = holder_on(briefed(work_at=ago(minutes=19)), "TD-7", NOW)
    assert not h.never_took and not h.stuck


def test_a_record_no_hook_reached_cannot_be_read_as_never_taking_a_turn():
    assert not holder_on(briefed(hook_seen_at=None), "TD-7", NOW).never_took


def test_a_start_is_stuck_only_at_its_composer_and_after_ten_minutes():
    assert not holder_on(briefed(state="working"), "TD-7", NOW).stuck
    young = briefed(created=ago(minutes=9, seconds=59), first_prompt_sent_at=ago(minutes=9))
    assert holder_on(young, "TD-7", NOW).never_took and not holder_on(young, "TD-7", NOW).stuck
    assert holder_on(briefed(created=ago(minutes=10), first_prompt_sent_at=ago(minutes=9)), "TD-7", NOW).stuck


@pytest.mark.parametrize(
    "fields",
    [
        {"pending": Pending(kind="permission", text="run it?")},
        {"pending": Pending(kind="question", text="which?")},
        {"unattended": False},
        {"suspended": {"at": "x", "by": "paul", "why": "alarm"}},
    ],
)
def test_a_start_waiting_held_or_the_persons_is_never_stuck(fields):
    assert not holder_on(briefed(**fields), "TD-7", NOW).stuck


def test_an_ended_start_that_never_took_is_lost_and_never_took():
    h = holder_on(briefed(state="exited"), "TD-7", NOW)
    assert h.lost and h.never_took and not h.stuck


# A question of its own holds the lease (design §4.9c *Lost*, TD-2898). Each close is written by the code that writes
# it in the product: the mail sweep for a `steer`'s lapse and an `ask`'s expiry, the reply path for an answer.


async def _asked(
    agent, tmp_path, how: str, about: str = "TD-7", tag: str = "", swept: timedelta = timedelta(seconds=61)
) -> tuple[list[MailEntry], datetime | None]:
    """The asker's outbox once its question about `about` was asked and, unless `how` is `open`, closed: `lapse` (a
    `steer` past its bound), `expire` (an `ask` to a session past its bound), `answer` (the person's reply). With the
    instant it closed, as the product wrote it. A lapse or an expiry is swept `swept` after now."""
    async with LocalClient() as person:

        async def mk(n: str) -> str:
            (tmp_path / n).mkdir(exist_ok=True)
            made = await person.call("create", name=n, dir=str(tmp_path / n), adapter="agentshell", argv=["bash"])
            return made["id"]

        asker, lead = await mk(f"asker{tag}"), await mk(f"lead{tag}")
        await person.call("set_controllers", id=asker, add=[lead])
        async with LocalClient(caller=asker) as c:
            if how in ("open", "lapse"):
                q = await c.call("msg", to="person", text="which?", kind="steer", default="mine", about=about, bound=60)
            elif how == "expire":
                q = await c.call("msg", to=lead, text="which?", kind="ask", about=about, bound=60)
            else:
                q = await c.call("msg", to="person", text="which?", kind="ask", about=about)
        mid = q["entry"]["id"]
        if how in ("lapse", "expire"):
            await agent._sweep_mail(datetime.now(UTC) + swept)
        elif how == "answer":
            await person.call("msg", text="yours", kind="reply", reply_to=mid)
        (e,) = [e for e in agent.sessions[asker].outbox if e.id == mid]
        reason = {"open": None, "lapse": "lapsed", "expire": "expired", "answer": "replied"}[how]
        assert e.closed_reason == reason and e.open == (how == "open")
        assert (e.expired_at is not None) == (how == "expire")  # a lapse writes `closed_at` alone
        closed = _parse(e.expired_at or e.closed_at) if not e.open else None
        outbox = list(agent.sessions[asker].outbox)
        for sid in (asker, lead):
            await person.call("kill", id=sid)
    return outbox, closed


def _holder(outbox, *, claimed: datetime, last: datetime, now: datetime, **fields) -> Holder:
    """A holder whose claim on TD-7 was taken at `claimed`, whose last turn, work and start are at `last`, with
    `outbox`; the caller's `open_ask` read as the home's pass reads it (`stage_fetch.sessions_read`)."""
    at = last.strftime("%Y-%m-%dT%H:%M:%SZ")
    s = session(claimed=None, created=at, turn_at=at, work_at=at, **fields)
    s.progress = [ProgressEntry(ref="TD-7", at=claimed.strftime("%Y-%m-%dT%H:%M:%SZ"))]
    s.outbox = outbox
    return holder_on(s, "TD-7", now, open_ask=any(e.open for e in outbox))


@pytest.mark.integration
async def test_an_open_question_about_the_entry_holds_the_lease_and_keeps_its_holder_from_silent(agent, tmp_path):
    outbox, _ = await _asked(agent, tmp_path, "open")
    now = datetime.now(UTC)
    h = _holder(outbox, claimed=now - timedelta(hours=13), last=now - timedelta(hours=12), now=now)
    assert not h.lease_lapsed and not h.lost and not h.silent
    # an ended holder is lost whatever it asked
    assert _holder(outbox, claimed=now - timedelta(hours=13), last=now, now=now, state="exited").lost
    # with no question of its own, the same claim has lapsed
    assert _holder([], claimed=now - timedelta(hours=13), last=now, now=now).lost


@pytest.mark.integration
async def test_an_open_question_about_another_reference_holds_nothing(agent, tmp_path):
    outbox, _ = await _asked(agent, tmp_path, "open", about="TD-8")
    now = datetime.now(UTC)
    h = _holder(outbox, claimed=now - timedelta(hours=13), last=now - timedelta(minutes=5), now=now)
    assert h.lease_lapsed and h.lost


@pytest.mark.integration
@pytest.mark.parametrize("how", ["lapse", "expire", "answer"])
async def test_a_closed_question_about_the_entry_holds_the_lease_for_a_whole_lease_from_its_close(agent, tmp_path, how):
    outbox, closed = await _asked(agent, tmp_path, how)
    claimed, last = closed - timedelta(hours=12), closed - timedelta(hours=11)
    assert not _holder(outbox, claimed=claimed, last=last, now=closed + timedelta(hours=1)).lease_lapsed
    assert not _holder(outbox, claimed=claimed, last=last, now=closed + timedelta(hours=11, minutes=59)).lease_lapsed
    assert _holder(outbox, claimed=claimed, last=last, now=closed + timedelta(hours=12)).lease_lapsed
    assert _holder(outbox, claimed=claimed, last=last, now=closed + timedelta(hours=13)).lost


@pytest.mark.integration
async def test_a_closed_question_about_another_reference_holds_nothing(agent, tmp_path):
    outbox, closed = await _asked(agent, tmp_path, "lapse", about="TD-8")
    h = _holder(outbox, claimed=closed - timedelta(hours=12), last=closed, now=closed + timedelta(hours=1))
    assert h.lease_lapsed and h.lost


@pytest.mark.integration
async def test_a_live_holder_is_not_silent_for_two_hours_after_its_own_question_closed(agent, tmp_path):
    """A design stage's look, waited out to its default: the claim and the last turn, work and start are 13 and 12
    hours old, and the wake's prompt has not landed. Its idle time runs from the lapse."""
    outbox, closed = await _asked(agent, tmp_path, "lapse")
    claimed, last = closed - timedelta(hours=13), closed - timedelta(hours=12)
    h = _holder(outbox, claimed=claimed, last=last, now=closed + timedelta(minutes=1))
    assert not h.lost and not h.silent and h.idle_for == timedelta(minutes=1)
    assert not _holder(outbox, claimed=claimed, last=last, now=closed + timedelta(hours=1, minutes=59)).silent
    h = _holder(outbox, claimed=claimed, last=last, now=closed + timedelta(hours=2))
    assert h.silent and not h.lost
    # about another reference, the 12 hours since its last turn read silent at once
    other, at = await _asked(agent, tmp_path, "lapse", about="TD-8", tag="2")
    assert _holder(other, claimed=at - timedelta(hours=1), last=at - timedelta(hours=12), now=at).silent


@pytest.mark.integration
async def test_with_two_closed_questions_the_lease_and_the_idle_time_run_from_the_newer_close(agent, tmp_path):
    """Two of its own questions about the entry closed 13 hours apart, the older first in the outbox (TD-2997): the
    newer close counts, so an hour after it the holder is neither lapsed nor silent. Read from the older, its lease
    would have lapsed an hour before and its idle time would be 14 hours."""
    older, first = await _asked(agent, tmp_path, "lapse")
    newer, second = await _asked(agent, tmp_path, "lapse", tag="2", swept=timedelta(hours=13))
    assert second - first > timedelta(hours=12)
    outbox = older + newer
    h = _holder(
        outbox, claimed=second - timedelta(hours=14), last=second - timedelta(hours=13), now=second + timedelta(hours=1)
    )
    assert not h.lease_lapsed and not h.lost and not h.silent and h.idle_for == timedelta(hours=1)
    # its lease runs a whole lease from the newer close, and no further
    assert _holder(outbox, claimed=first, last=first, now=second + timedelta(hours=12)).lease_lapsed


# -- a holder the machine ended (§4.9c act 4 *A kill counts no offer, once a stage*, TD-2819) --


@pytest.mark.parametrize(
    "ended",
    [
        {"how": "signal", "at": "x", "signal": 9},
        {"how": "signal", "at": "x", "signal": 9, "oom": "2026-12-02T22:14:03Z"},
        {"how": "signal", "at": "x", "signal": 15},
        {"how": "gone", "at": "x", "found": "x"},
    ],
)
def test_a_holder_the_machine_ended_is_killed_and_lost(ended):
    h = holder_on(session(state="exited", ended=ended), "TD-7", NOW)
    assert h.killed and h.lost and not h.ended_by_stop


@pytest.mark.parametrize(
    "ended",
    [
        {"how": "signal", "at": "x", "signal": 1},  # the person's own quits
        {"how": "signal", "at": "x", "signal": 2},
        {"how": "signal", "at": "x", "signal": 9, "reason": "prompt_input_exit"},
        {"how": "signal", "at": "x", "signal": 9, "reason": "logout"},
        {"how": "pane", "at": "x", "code": 0},
        {"how": "tool", "at": "x"},
    ],
)
def test_a_holder_ended_otherwise_is_not_killed(ended):
    h = holder_on(session(state="exited", ended=ended), "TD-7", NOW)
    assert h.lost and not h.killed


def test_a_kill_pressed_counts_as_a_stop_never_a_free_kill():
    s = session(state="exited", ended={"how": "kill", "by": "person", "at": ago(minutes=1)})
    h = holder_on(s, "TD-7", NOW)
    assert h.ended_by_stop and not h.killed


def test_a_gone_record_and_a_live_holder_are_not_killed():
    assert not holder_on(None, "TD-7", NOW).killed
    assert not holder_on(session(ended={"how": "gone", "at": "x"}), "TD-7", NOW).killed  # not ended: a stale mark


@pytest.mark.parametrize(
    ("row", "waits"),
    [
        ({"gates": {"until": ["2999-01-01"], "events": []}, "blocked_by": ["until 2999-01-01"]}, True),
        ({"gates": {"until": ["2999-01-01"], "events": []}, "blocked_by": ["TD-2", "until 2999-01-01"]}, True),
        ({"gates": {"until": [], "events": [{"name": "live", "why": ""}]}, "blocked_by": ["event (live)"]}, True),
        ({"blocked_by": ["decision (techlead)"]}, True),
        ({"blocked_by": ["decision (paul)"]}, True),
        ({"gates": {"until": [READ_AT.date().isoformat()], "events": []}, "blocked_by": []}, False),
        ({"blocked_by": ["TD-2"]}, True),
        ({"blocked_by": [], "parts_open": ["TD-2"]}, False),
    ],
    ids=["until", "until beside an id", "event", "another's decision", "the person's", "the day come", "id", "part"],
)
def test_the_reading_says_whether_the_entrys_blocked_by_keeps_it_waiting(row, waits):
    got = reading_on(None, facts(entry={"id": "TD-9", **row}))
    assert got is not None and got.entry_waits is waits


# -- an entry that still blocks it holds the offer too (§4.9c, TD-3768) --------------------------------------


@pytest.mark.parametrize(
    ("blocked", "over", "waits"),
    [
        (["TD-2"], [], True),
        (["TD-2"], ["TD-2"], False),
        (["TD-2", "TD-3"], ["TD-2"], True),  # one added after the answer
        (["step (paul)"], [], True),
        ([], ["TD-2"], False),
    ],
    ids=["blocked", "answered over", "added later", "a step", "nothing left"],
)
def test_the_reading_holds_a_record_behind_what_its_answer_did_not_go_past(blocked, over, waits):
    record = {**new_record("TD-9", "build-review", "build"), "answer_over": over}
    got = reading_on(record, facts(entry={"id": "TD-9", "blocked_by": blocked}))
    assert got is not None and (got.entry_waits, got.behind) == (waits, tuple(blocked))


def test_an_answer_gone_past_a_blocker_does_not_go_past_a_date():
    record = {**new_record("TD-9", "build-review", "build"), "answer_over": ["TD-2"]}
    row = {"id": "TD-9", "blocked_by": ["TD-2", "until 2999-01-01"], "gates": {"until": ["2999-01-01"], "events": []}}
    got = reading_on(record, facts(entry=row))
    assert got is not None and got.entry_waits and got.behind == ("TD-2",)


@pytest.mark.parametrize(("stage", "review"), [("second-read", True), ("build", False)])
def test_a_record_says_whether_its_stage_is_a_review(stage, review):
    # what reconcile needs to move a review with nothing to read (design §4.9c *An end that hands nothing over …*)
    got = reading_on({**LIVE, "stage": stage, "pr": None}, facts(doc=FLOW, rows=()))
    assert got.at_review is review
