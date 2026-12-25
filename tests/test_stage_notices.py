"""A notice of the machinery's own is read from the record that holds it (design §4.4b, TD-3599)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from test_stage_job_pass import FLOW, put, store  # noqa: F401
from test_stage_tick import a_pass, quiet, root  # noqa: F401 — `quiet` and `root` are fixtures

from shiftlead import stage_audit, stage_job, stage_job_make, stage_notices, stage_tick
from shiftlead.stage_acts import Holder
from shiftlead.stage_end import Refused
from shiftlead.stage_job import JobAct, JobReading
from shiftlead.stage_tick import Kept
from shiftlead.stagerecord import StageStore
from shiftlead.ui import queue as queue_mod
from shiftlead.ui.app import templates
from shiftlead.ui.inbox import inbox_sections, notice_rows

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
JOB = "pr-7"
WHY = "two job sessions in a row were lost or went silent"
ROWS = [{"number": 7, "state": "open", "url": "https://forge/7"}]
ORDER = {"id": "board:1a2b3c4d", "decided": {"date": "2026-11-24"}}


def waiting(store, key=JOB, seat="unheld-pull-requests", reason=WHY, **kw):  # noqa: F811
    record = put(store, key, seat, **kw)
    store.put_job(stage_job.to_person(record, reason, "2026-11-25T10:00:00Z"), "to the person")


def UNREAD(_pr):
    raise AssertionError("a pull request's job reads no pull request")


def read(store, rows=ROWS, orders=()):  # noqa: F811
    return stage_notices.notices(store.jobs(), store.audits(), rows=rows, orders=orders, docs={})


def test_a_job_that_goes_to_the_person_draws_one_notice_on_its_pull_request(store):  # noqa: F811
    waiting(store)
    (got,) = read(store)
    assert (got["key"], got["object"], got["pr"], got["reason"], got["count"]) == (JOB, "pr:7", 7, WHY, 1)
    assert got["job"] and got["url"] == "https://forge/7" and got["since"] == "2026-11-25T10:00:00Z"


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_the_notice_goes_when_the_pull_request_merges_or_closes(store, state):  # noqa: F811
    waiting(store)
    assert read(store, rows=[{"number": 7, "state": state}]) == []


def test_a_board_answers_notice_goes_with_its_line(store):  # noqa: F811
    waiting(store, "board-1a2b3c4d", "board-answers")
    assert [n["object"] for n in read(store, orders=[ORDER])] == ["board:1a2b3c4d"]
    assert read(store, orders=[]) == []


def test_a_second_stop_on_one_object_adds_no_second_notice(store):  # noqa: F811
    waiting(store)
    stage_notices.offer_again(store, JOB, UNREAD)
    assert read(store) == [] and store.job(JOB)["waits"] is None and store.job(JOB)["offers"] == 0
    store.put_job(stage_job.to_person(store.job(JOB), "another reason"), "again")
    (got,) = read(store)
    assert (got["reason"], got["count"]) == ("another reason", 2)


@pytest.mark.parametrize("state", ["closed", "merged"])
def test_offer_again_after_a_closed_pull_request_leads_to_a_fresh_offer(store, state):  # noqa: F811
    key = "board-1a2b3c4d"
    record = put(store, key, "board-answers", pr=12, branch="old", stage="review", verdicts={"review": {"head": "h"}})
    reach = stage_job_make.JobReach(lambda *a, **k: "s-2", lambda *a: None, lambda h: False)
    named = {"seat": "board-answers", "obj": "1a2b3c4d", "team": "t", "opened_at": "x", "doc": FLOW}
    gone = JobReading(own_pr="closed", may_start=True)
    assert stage_job.choose(record, gone) == JobAct("reconcile", "pr-closed")
    assert stage_job_make.make(store, key, stage_job.choose(record, gone), gone, reach, **named).made
    assert [n["reason"] for n in read(store, orders=[ORDER])] == [stage_job_make.PR_CLOSED]
    stage_notices.offer_again(store, key, lambda n: {"number": n, "state": state})
    got = store.job(key)
    assert (got["pr"], got["branch"], got["stage"], got["verdicts"]) == (None, None, None, {})
    # with no pull request on the record the pass reads none, so `own_pr` is None
    assert stage_job.choose(got, JobReading(may_start=True)) == JobAct("offer")


def test_offer_again_keeps_an_open_pull_request_and_refuses_an_unread_one(store):  # noqa: F811
    key = "board-1a2b3c4d"
    waiting(store, key, "board-answers", pr=12, branch="mine")
    with pytest.raises(Refused, match="could not be read"):
        stage_notices.offer_again(store, key, lambda n: None)
    assert store.job(key)["waits"] == "person"
    stage_notices.offer_again(store, key, lambda n: {"number": n, "state": "open"})
    assert (store.job(key)["waits"], store.job(key)["pr"], store.job(key)["branch"]) == (None, 12, "mine")


def test_dismiss_stands_until_the_reason_changes(store):  # noqa: F811
    waiting(store)
    with pytest.raises(Refused, match="another reason"):
        stage_notices.dismiss(store, JOB, "what it said before")
    stage_notices.dismiss(store, JOB, WHY)
    assert read(store) == [] and store.job(JOB)["waits"] == "person"
    store.put_job({**store.job(JOB), "person_reason": "a new one"}, "changed")
    assert [n["reason"] for n in read(store)] == ["a new one"]


def test_a_press_on_a_notice_that_left_is_refused(store):  # noqa: F811
    put(store, JOB, "unheld-pull-requests")
    assert "no longer waits" in stage_tick.notice_press(store.root, JOB, "offer")["refused"]
    assert "nothing to offer" in stage_tick.notice_press(store.root, "audit:t/docs", "offer")["refused"]


def test_an_audits_notice_goes_at_its_next_good_run(store):  # noqa: F811
    run = {"started_at": "2026-11-25T10:00:00Z", "base": "b" * 40}
    person = stage_audit.person_fields(run, "the tree would not build", "2026-11-25T10:30:00Z")
    store.put_audit("t", "docs", stage_audit.finished(run, "other", "why", NOW, person=person))
    (got,) = read(store)
    assert (got["key"], got["object"], got["job"], got["count"]) == ("audit:t/docs", "docs of t", False, 1)
    again = stage_audit.started("h", "c" * 40, NOW, prior=store.audit("t", "docs"))
    store.put_audit("t", "docs", again)
    assert len(read(store)) == 1, "it stands while the next run runs"
    store.put_audit("t", "docs", stage_audit.finished(again, "nothing-found", "read", NOW))
    assert read(store) == []


@pytest.mark.parametrize("outcome", ["findings-filed", "nothing-found", "other"])
def test_a_reason_left_on_an_ended_record_draws_only_where_the_run_stopped(store, outcome):  # noqa: F811
    run = {"started_at": "2026-11-25T10:00:00Z", "base": "b" * 40}
    person = stage_audit.person_fields(run, "the tree would not build", "2026-11-25T10:30:00Z")
    left = {**stage_audit.finished(run, outcome, "said", NOW), **person}  # as a build before TD-3599's left it
    stopped = 1 if outcome == "other" else 0
    store.put_audit("t", "docs", left)
    assert len(read(store)) == stopped
    store.put_audit("t", "docs", stage_audit.started("h", "c" * 40, NOW, prior=store.audit("t", "docs")))
    assert len(read(store)) == stopped, "and while the next run runs"


def test_the_job_pass_writes_nothing_outside_the_record(store):  # noqa: F811
    """A job that goes to the person writes no file in any repo: `JobReach` has no writer of one."""
    put(store, holder="s-1", offers=2)
    reach = stage_job_make.JobReach(lambda *a, **k: "s-2", lambda *a: None, lambda h: False)
    act, reading = JobAct("offer-again", "to-person"), JobReading(may_start=True, holder=Holder(ended=True))
    named = {"seat": "board-answers", "obj": "1a2b3c4d", "team": "t", "opened_at": "x", "doc": FLOW}
    got = stage_job_make.make(store, "board-1a2b3c4d", act, reading, reach, **named)
    assert got.made and store.job("board-1a2b3c4d")["person_reason"] == stage_job_make.LOST_TWICE


def boards(**lines):
    return {"boards": [{"items": [{"key": f"board:{k}", "text": v} for k, v in lines.items()]}]}


LINE = (
    "The built-in seat for pull requests nobody holds stopped on pr:7: the gate gave no reading. Close this line to "
    "have it offered again."
)
AUDIT_LINE = "The audit docs of team t stopped in its run: why. Its next run comes on its clock."


def test_the_old_lines_are_closed_once_and_their_records_keep_their_wait(store):  # noqa: F811
    put(store, JOB, "unheld-pull-requests", waits="person", person_line="aaaa0001")
    # a line the reading does not hold (one written just before it was read) is not the person's close
    put(store, "pr-8", "unheld-pull-requests", waits="person", person_line="aaaa0009", offers=2)
    run = stage_audit.started("h", "c" * 40, NOW)
    person = stage_audit.person_fields(run, "the tree would not build", "2026-11-25T10:30:00Z")
    ended = stage_audit.finished(run, "other", "why", NOW, person=person)
    store.put_audit("t", "docs", {**ended, "person_line": "aaaa0008"})
    closed: list[str] = []
    found = boards(aaaa0001=LINE, aaaa0002=AUDIT_LINE, aaaa0003="Deploy the thing. Close this line to have it offered.")
    stage_notices.retire(store, found, closed.append)
    assert sorted(closed) == ["aaaa0001", "aaaa0002"], "a person's own line is never closed"
    kept = store.job(JOB)
    assert "person_line" not in kept and kept["waits"] == "person"
    unread = store.job("pr-8")
    assert "person_line" not in unread and unread["waits"] == "person" and unread["offers"] == 2
    assert "person_line" not in store.audit("t", "docs")
    assert [n["key"] for n in read(store) if not n["job"]] == ["audit:t/docs"]
    stage_notices.retire(store, boards(), closed.append)
    assert len(closed) == 2


def test_a_line_that_cannot_be_closed_is_kept_and_tried_again(store):  # noqa: F811
    put(store, JOB, "unheld-pull-requests", waits="person", person_line="aaaa0001")

    def fails(_line):
        raise OSError("no origin")

    stage_notices.retire(store, boards(aaaa0001=LINE), fails)
    assert store.job(JOB)["person_line"] == "aaaa0001" and read(store) == [], "not said twice meanwhile"
    stage_notices.retire(store, {"error": "unread"}, fails)
    assert store.job(JOB)["person_line"] == "aaaa0001"


def test_the_row_counts_in_needs_you_and_draws_on_its_pull_requests_card():
    notice = {"key": JOB, "job": True, "seat": "pull requests nobody holds", "object": "pr:7", "pr": 7, "entry": None,
              "reason": WHY, "since": "2026-11-25T10:00:00Z", "count": 2, "url": ""}  # fmt: skip
    rows = notice_rows({"/r/shiftlead": {"name": "shiftlead", "notices": [notice]}}, NOW)
    (row,) = rows
    assert row["text"].endswith("2 times") and row["subject"] and WHY in row["text"]
    got = inbox_sections([], states=rows, now=NOW)
    assert got["count"] == 1 and got["needs"][0]["home"] == "inbox"
    home = queue_mod.item_home({**row, "entry": "TD-5"}, {"shiftlead#TD-005": ("shiftlead#TD-005", "shiftlead#TD-005")})
    assert (home["home"], home["on_card"]) == ("queue", "shiftlead#TD-005")
    assert queue_mod.want_of(row, "needs") == "do" and queue_mod.item_ref(row) == ""
    # a pull request nobody holds names no entry: its card is the one the reading's `pr:` key names
    index = {"shiftlead#TD-005": ("shiftlead#TD-005", "shiftlead#TD-005"), "pr:shiftlead#7": ("", "shiftlead#TD-005")}
    home = queue_mod.item_home(row, index)
    assert (row["entry"], home["home"], home["on_card"]) == (None, "queue", "shiftlead#TD-005")


def test_on_a_card_both_presses_stand_in_the_answer_bar():
    """A card's sheet hides `.mfoot`: the two controls drawn there are not on the card at all."""
    from shiftlead.ui import ticket

    row = notice_rows({"/r/s": {"name": "s", "notices": [{"key": JOB, "job": True, "object": "pr:7"}]}}, NOW)[0]
    drawn = templates.get_template("queue_mail.html").render(e={**row, "home": "queue", "want": "do"}, section="needs")
    html = str(ticket.item(drawn, "do")["html"])
    bar = html[html.index('<div class="row gap wrap qabar">') :]
    assert 'data-act="notice_offer"' in bar and 'data-act="notice_dismiss"' in bar and "mfoot" not in html


# -- from the pass to the page ---------------------------------------------------------------------------------------


async def test_a_waiting_record_of_a_repo_no_team_names_reaches_the_repos_view(agent, root, monkeypatch):  # noqa: F811
    store = StageStore(root)  # noqa: F811
    waiting(store)
    monkeypatch.setattr(stage_tick.reports, "pr_state_row", UNREAD)
    reading = {"work_orders": {"orders": []}, "boards": {"boards": []}, "prs": {"open": ROWS, "recent": []}}
    agent._repos[str(root)] = reading
    await agent._unteamed_notices(stage_tick, {"fx": str(root)}, set())
    (got,) = agent._repo_view(str(root))["notices"]
    assert (got["key"], got["reason"], got["url"]) == (JOB, WHY, "https://forge/7")


def test_a_pass_over_a_teams_repo_hands_back_its_notices(root, quiet):  # noqa: F811
    waiting(StageStore(root))
    got = a_pass(root, Kept(), orders=[], pr_orders=[], boards={"boards": []}, prs={"open": ROWS, "recent": []})
    assert [n["key"] for n in got.notices] == [JOB]


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_a_shut_pull_request_the_reading_no_longer_holds_is_read_once(root, monkeypatch, state):  # noqa: F811
    waiting(StageStore(root))
    asked: list[int] = []

    def read_one(_root, n):
        asked.append(n)
        return {"number": n, "state": state}

    monkeypatch.setattr(stage_tick.reports, "pr_state_row", read_one)
    for _ in range(3):
        assert stage_tick.unteamed_notices(root, [], None, {"open": [], "recent": []}) == []
    assert asked == [7]
