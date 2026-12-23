"""TD-3461, design §4.9c act 4 *A full temporary disk holds the act, and its end brings the nudge*: while a host's pool
is full a live holder there is neither nudged, silent, stuck nor lapsed; a spell's end counts as a turn; a holder the
spell stopped is sent its line at once; and its first loss in a stage counts no offer (`full-disk`)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import park_ticks

from sessionorc.agent_common import stage_rest
from sessionorc.models import MailEntry, ProgressEntry, Session
from shiftlead import stage_audit, stage_job, stage_start
from shiftlead.stage_acts import NUDGE, Act, Reading, choose
from shiftlead.stage_audit import AuditReading
from shiftlead.stage_job import JobReading
from shiftlead.stage_read import holder_on

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
TID = "TD-7"
HOST = "h"


def ago(**delta: Any) -> str:
    return (NOW - timedelta(**delta)).isoformat()


def spell(since: timedelta, until: timedelta | None = None) -> dict[str, str]:
    """A spell begun `since` ago and ended `until` ago (None: still open)."""
    out = {"since": (NOW - since).isoformat()}
    if until is not None:
        out["until"] = (NOW - until).isoformat()
    return out


def session(rest: timedelta, **fields: Any) -> Session:
    """A live, unattended holder on `HOST`, hook-confirmed `idle` since `rest` ago."""
    stamp = ago(seconds=rest.total_seconds())
    base = {"state": "idle", "confidence": "hook", "unattended": True, "created": ago(hours=20)}
    base |= {"turn_at": stamp, "since": stamp, "host": HOST}
    return Session(id="s1", name="build-td-7", kind="agent", adapter="claude-code", dir="/r", **{**base, **fields})


def on(*spells: dict[str, str]) -> dict[str, list[dict[str, str]]]:
    return {HOST: list(spells)}


def record(*, offers: int = 1, history: tuple[dict[str, Any], ...] = (), entered: str | None = None) -> dict[str, Any]:
    base = {"stage": "build", "holder": "s1", "offers": offers, "waits": None, "history": list(history)}
    return {**base, "entered_at": entered or ago(hours=18)}


def entry_act(s: Session, disk_full: Any, rec: dict[str, Any] | None = None, **kw: Any) -> Act | None:
    holder = holder_on(s, TID, NOW, disk_full=disk_full, **kw)
    return choose(rec or record(), Reading(holder=holder, may_start=True))


def job_act(s: Session, disk_full: Any, rec: dict[str, Any] | None = None) -> Any:
    job = {"id": "pr-1", "holder": "s1", "offers": 1, "stage": None, "waits": None, "entered_at": ago(hours=18)}
    holder = holder_on(s, "pr-1", NOW, disk_full=disk_full)
    return stage_job.choose(rec or job, JobReading(holder=holder, may_start=True))


def audit_act(s: Session, disk_full: Any, run: dict[str, Any] | None = None) -> Any:
    run = run or {"holder": "s1", "offers": 1, "started_at": ago(hours=18)}
    holder = holder_on(s, "audit:t/a", NOW, disk_full=disk_full)
    every = stage_audit.clock("1 days")
    return stage_audit.choose(run, every, AuditReading(holder=holder, may_start=True), NOW)


def every(s: Session, disk_full: Any) -> tuple[str | None, ...]:
    out = []
    for act in (entry_act(s, disk_full), job_act(s, disk_full), audit_act(s, disk_full)):
        out.append(None if act is None else f"{act.name}{':' + act.case if act.case else ''}")
    return tuple(out)


NOTHING = (None, None, None)
NUDGED = ("nudge", "nudge", "nudge")
SILENT = ("offer-again:silent", "offer-again:silent", "offer-again:silent")
FULL = ("offer-again:full-disk", "offer-again:full-disk", "offer-again:full-disk")


@pytest.mark.parametrize("rest", [timedelta(hours=3), timedelta(hours=13)])
def test_while_the_spell_is_open_a_holder_gets_no_line_and_is_not_replaced(rest):
    # one whose rest began in the spell, and (below) one at rest since before it
    for disk_full in (on(spell(rest + timedelta(minutes=1))), on(spell(timedelta(minutes=10)))):
        s = session(rest, created=ago(hours=30))
        s.progress = [ProgressEntry(ref=TID, status="claimed", at=ago(hours=13), source="declared")]
        assert every(s, disk_full) == NOTHING
        h = holder_on(s, TID, NOW, disk_full=disk_full)
        assert not h.lease_lapsed and not h.silent and not h.nudge_due and not h.stuck


def test_a_start_that_never_took_is_not_stuck_in_a_spell_and_has_ten_minutes_after_it():
    s = session(timedelta(hours=3), created=ago(hours=3), hook_seen_at=ago(hours=3))
    assert not holder_on(s, TID, NOW, disk_full=on(spell(timedelta(hours=4)))).stuck
    assert not holder_on(s, TID, NOW, disk_full=on(spell(timedelta(hours=4), timedelta(minutes=9)))).stuck
    assert holder_on(s, TID, NOW, disk_full=on(spell(timedelta(hours=4), timedelta(minutes=10)))).stuck


def test_the_spells_end_sends_the_disk_line_at_once_though_its_rest_is_under_twenty_minutes():
    disk_full = on(spell(timedelta(minutes=10), timedelta(minutes=1)))
    s = session(timedelta(minutes=5))
    assert every(s, disk_full) == NUDGED
    h = holder_on(s, TID, NOW, disk_full=disk_full)
    assert h.spell_stopped and h.rest == NOW - timedelta(minutes=5)  # the rest's own instant names the nudge
    sent: list[str] = []

    def send(_holder: str, _rest: datetime, line: str) -> dict[str, str]:
        sent.append(line)
        return {"answer": "sent"}

    stage_start.nudge_holder(send, "s1", h.rest, h.idle_for, "stage", TID, "design", disk=h.spell_stopped)
    assert sent == [
        "[shiftlead] this machine's temporary disk was full and has space again, so commands start. Carry on from "
        "where you stopped with `TD-7`, stage `design`, and run `ao stage end` when its work is done."
    ]
    assert "`pr-1`, and" in stage_start.nudge_line("job", "pr-1", 5, disk=True)  # no stage for a job or an audit
    # once it takes a turn, nothing: it keeps its entry, and the record's offers are untouched
    assert every(session(timedelta(minutes=0)), disk_full) == NOTHING


def test_a_holder_that_takes_no_turn_is_silent_two_hours_after_the_end_and_counts_no_offer():
    for end, expected in ((timedelta(minutes=119), NOTHING), (timedelta(hours=2), FULL)):
        rest = end + timedelta(minutes=30)
        s = session(rest)
        s.stage_nudge = {"rest": stage_rest(s).isoformat(), "tried_at": ago(seconds=end.total_seconds()), "sent": 1}
        s.stage_nudge["sent_at"] = s.stage_nudge["tried_at"]
        assert every(s, on(spell(rest + timedelta(minutes=1), end))) == expected


def _tried(s: Session) -> Session:
    s.stage_nudge = {"rest": stage_rest(s).isoformat(), "tried_at": ago(hours=1), "sent_at": ago(hours=1), "sent": 1}
    return s


def _lost_row(case: str, at: str) -> dict[str, Any]:
    return {"outcome": "lost", "reason": case, "at": at}


def test_a_second_full_disk_loss_in_the_same_stage_counts_and_an_answer_starts_the_count_again():
    disk_full = on(spell(timedelta(hours=4), timedelta(hours=2, minutes=30)))
    s = _tried(session(timedelta(hours=3)))
    first = entry_act(s, disk_full)
    assert first == Act("offer-again", "full-disk", counted=False)
    row = _lost_row("full-disk", ago(hours=5))
    second = entry_act(s, disk_full, record(history=(row,)))
    assert second == Act("offer-again", "silent")
    assert entry_act(s, disk_full, record(history=(row,), entered=ago(hours=4))) == first
    # offers at 2, one full-disk loss already: the person
    assert entry_act(s, disk_full, record(offers=2, history=(row,))) == Act("offer-again", "to-person")

    job = {"id": "pr-1", "holder": "s1", "offers": 1, "stage": None, "waits": None, "entered_at": ago(hours=18)}
    act = job_act(s, disk_full, job)
    assert act == stage_job.JobAct("offer-again", "full-disk", counted=False)
    after = stage_job.offered(job, "s2", act)
    assert after["offers"] == 1 and after["history"][-1]["reason"] == "full-disk"
    assert job_act(s, disk_full, {**after, "holder": "s1"}).case == "silent"
    review = stage_job.choose(job, JobReading(holder=holder_on(s, "pr-1", NOW, disk_full=disk_full), may_start=True,
                                              at_job_stage=False))  # fmt: skip
    assert review.case == "review-full-disk" and stage_job.full_disk_spent(stage_job.offered(job, "s2", review))

    run = {"holder": "s1", "offers": 1, "started_at": ago(hours=18)}
    act = audit_act(s, disk_full, run)
    assert act == stage_audit.AuditAct("offer-again", "full-disk", counted=False)
    after = stage_audit.again(run, "s2", act)
    assert after["full_disk"] is True and after["offers"] == 1
    assert audit_act(s, disk_full, {**after, "holder": "s1"}).case == "silent"


def test_a_rest_two_minutes_before_the_spell_is_in_it_and_ten_before_is_not():
    start = timedelta(hours=4)
    disk_full = on(spell(start, timedelta(hours=2, minutes=30)))
    near = _tried(session(start + timedelta(minutes=2)))
    assert every(near, disk_full) == FULL
    far = _tried(session(start + timedelta(minutes=10)))
    assert every(far, disk_full) == SILENT  # the ordinary loss, counted
    assert not holder_on(far, TID, NOW, disk_full=disk_full).spell_stopped


def test_a_session_that_fills_the_disk_again_after_three_lines_gets_no_fourth():
    disk_full = on(spell(timedelta(minutes=10), timedelta(minutes=1)))
    s = session(timedelta(minutes=5))
    s.stage_nudge = {"rest": ago(minutes=20), "tried_at": ago(minutes=20), "sent_at": ago(minutes=20), "sent": 3}
    assert every(s, disk_full) == NOTHING


def test_one_hung_in_a_turn_since_the_spell_gets_no_line_and_is_full_disk_two_hours_after_it():
    for end, expected in ((timedelta(minutes=30), NOTHING), (timedelta(hours=2), FULL)):
        stamp = ago(seconds=(end + timedelta(minutes=10)).total_seconds())
        s = session(timedelta(minutes=5), state="stalled?", turn_at=stamp, work_at=stamp)
        assert every(s, on(spell(end + timedelta(minutes=20), end))) == expected


def test_a_background_shell_that_ended_in_the_spell_makes_it_one_the_spell_stopped():
    disk_full = on(spell(timedelta(hours=1), timedelta(minutes=1)))
    s = session(timedelta(hours=2), shells_at=ago(minutes=30))
    h = holder_on(s, TID, NOW, disk_full=disk_full)
    assert h.spell_stopped and h.full_disk and h.nudge_due


@pytest.mark.parametrize(
    "ended, case",
    [
        (None, "full-disk"),
        ({"how": "gone", "at": "x"}, "killed"),
        ({"how": "kill", "by": "person", "at": "x"}, "stopped"),
    ],
)
def test_a_holder_that_exits_in_a_spell(ended, case):
    disk_full = on(spell(timedelta(minutes=30)))
    s = session(timedelta(minutes=10), state="exited", ended=ended)
    assert entry_act(s, disk_full).case == case
    assert job_act(s, disk_full).case == case
    assert audit_act(s, disk_full).case == case


def test_a_spell_on_another_host_changes_nothing():
    elsewhere = {"other": [spell(timedelta(hours=4))]}
    s = session(timedelta(hours=3))
    assert every(s, elsewhere) == every(s, None) == NUDGED
    h = holder_on(s, TID, NOW, disk_full=elsewhere)
    assert not h.full and not h.full_disk and h.silent_for is None


def test_an_open_question_and_a_spell_together_hold_nothing_wrongly():
    s = session(timedelta(hours=3))
    s.outbox = [MailEntry(id="m1", from_="s1", to=["person"], at=ago(hours=3), kind="ask", text="?", about=TID)]
    h = holder_on(s, TID, NOW, open_ask=True, disk_full=on(spell(timedelta(hours=4), timedelta(minutes=1))))
    assert not h.silent and not h.nudge_due


async def test_three_sessions_the_spell_stopped_are_sent_their_lines_a_minute_apart(agent, monkeypatch):
    await park_ticks(agent)
    lines: list[str] = []

    async def send(_s, text):
        lines.append(text)
        return True

    monkeypatch.setattr(agent, "_policy_send", send)
    monkeypatch.setattr(agent, "_profile_gated", lambda *a, **k: False)
    held = []
    for n in range(3):
        s = Session(id=f"ao-{n}", name=f"w{n}", kind="agent", adapter="claude-code", dir="/tmp", host=agent.host)
        s.state, s.confidence, s.unattended = "idle", "hook", True
        s.created = s.since = s.turn_at = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
        agent.sessions[s.id] = s
        held.append(s)
    answers = []
    for _ in range(3):
        for s in held:
            if not s.stage_nudge:
                answers.append((await agent.rpc_stage_nudge(s.id, stage_rest(s).isoformat(), "x"))["answer"])
        agent._stage_nudged_at -= timedelta(minutes=1)
    assert answers == ["sent", "later", "later", "sent", "later", "sent"] and len(lines) == 3


def test_the_nudge_act_of_a_holder_the_spell_stopped_is_a_nudge():
    s = session(timedelta(minutes=5))
    assert entry_act(s, on(spell(timedelta(minutes=10), timedelta(minutes=1)))) == NUDGE
