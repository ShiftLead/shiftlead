"""TD-3459, design §4.9c act 4 *Nudged before it is replaced*: a stage's, a job's or an audit's holder at rest 20
minutes with its stage not ended is sent one line through its host, before it can read silent, and is replaced only
where it does not answer; and *A second loss names the pull request*."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import park_ticks

from sessionorc import containers
from sessionorc.agent_common import RpcError, stage_rest
from sessionorc.models import NODE_OWNED, MailEntry, Pending, Session, apply_node
from shiftlead import stage_audit, stage_job, stage_make, stage_start
from shiftlead.stage_acts import NUDGE, Act, Reading, cannot_nudge, choose
from shiftlead.stage_audit import AuditReading
from shiftlead.stage_job import JobReading
from shiftlead.stage_read import holder_on

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
TID = "TD-7"


def ago(**delta: Any) -> str:
    return (NOW - timedelta(**delta)).isoformat()


def session(rest: timedelta, **fields: Any) -> Session:
    """A live, unattended holder hook-confirmed `idle` whose last instant is `rest` ago."""
    base = {
        "state": "idle",
        "confidence": "hook",
        "unattended": True,
        "created": ago(hours=6),
        "turn_at": ago(**{"seconds": rest.total_seconds()}),
        "since": ago(**{"seconds": rest.total_seconds()}),
    }
    return Session(id="s1", name="build-td-7", kind="agent", adapter="claude-code", dir="/r", **{**base, **fields})


def tried(s: Session, *, ago_: timedelta, sent: int = 0, went_in: bool = False) -> Session:
    s.stage_nudge = {
        "rest": stage_rest(s).isoformat(),
        "tried_at": (NOW - ago_).isoformat(),
        "sent_at": (NOW - ago_).isoformat() if went_in else None,
        "sent": sent,
    }
    return s


def entry_act(s: Session, *, may_start: bool = True) -> Act | None:
    record = {"stage": "build", "holder": "s1", "offers": 1, "waits": None, "entered_at": ago(hours=9)}
    return choose(record, Reading(holder=holder_on(s, TID, NOW), may_start=may_start))


def job_act(s: Session) -> Any:
    record = {"id": "pr-6153", "holder": "s1", "offers": 1, "stage": None, "waits": None, "entered_at": ago(hours=9)}
    return stage_job.choose(record, JobReading(holder=holder_on(s, "pr-6153", NOW), may_start=True))


def audit_act(s: Session) -> Any:
    run = {"holder": "s1", "offers": 1, "started_at": ago(hours=9)}
    every = stage_audit.clock("1 days")
    return stage_audit.choose(run, every, AuditReading(holder=holder_on(s, "audit:t/a", NOW), may_start=True), NOW)


def names(s: Session) -> tuple[str | None, str | None, str | None]:
    """The act an entry's, a job's and an audit's chooser take on the holder `s`, by name and case."""
    e, j, a = entry_act(s), job_act(s), audit_act(s)
    return tuple(None if x is None else f"{x.name}{':' + x.case if x.case else ''}" for x in (e, j, a))  # type: ignore[return-value]


NUDGED = ("nudge", "nudge", "nudge")
SILENT = ("offer-again:silent", "offer-again:silent", "offer-again:silent")
NOTHING = (None, None, None)


def test_nineteen_minutes_is_no_act_and_twenty_is_one_line_for_each_kind_of_holder():
    assert names(session(timedelta(minutes=19))) == NOTHING
    assert names(session(timedelta(minutes=20))) == NUDGED
    assert entry_act(session(timedelta(minutes=20))) == NUDGE


def test_a_line_gone_in_for_this_rest_is_not_sent_again():
    s = tried(session(timedelta(minutes=25)), ago_=timedelta(minutes=5), sent=1, went_in=True)
    assert names(s) == NOTHING


def test_a_turn_after_the_line_starts_a_new_rest_with_its_own_line_up_to_three():
    s = session(timedelta(minutes=21))
    s.stage_nudge = {"rest": ago(minutes=50), "tried_at": ago(minutes=30), "sent_at": ago(minutes=30), "sent": 1}
    assert names(s) == NUDGED  # a second line, for the rest begun after its turn
    s.stage_nudge["sent"] = 2
    assert names(s) == NUDGED  # a third
    s.stage_nudge["sent"] = 3
    assert names(s) == NOTHING  # no fourth
    s3 = session(timedelta(hours=2))
    s3.stage_nudge = {"rest": ago(hours=3), "tried_at": ago(hours=3), "sent_at": ago(hours=3), "sent": 3}
    assert names(s3) == SILENT  # and silent at two hours


def test_one_that_takes_no_turn_is_silent_at_two_hours_once_its_line_was_tried_twenty_minutes_before():
    s = tried(session(timedelta(minutes=119)), ago_=timedelta(minutes=99), sent=1, went_in=True)
    assert names(s) == NOTHING
    s = tried(session(timedelta(hours=2)), ago_=timedelta(minutes=100), sent=1, went_in=True)
    assert names(s) == SILENT


@pytest.mark.parametrize("state", ["working", "stalled?"])
def test_a_holder_hung_inside_a_turn_gets_no_line_and_is_silent_at_two_hours_whatever_its_flips(state):
    # its state started again ten minutes ago, at a flip: Silent's clock is its four instants, not its rest
    s = session(timedelta(minutes=30), state=state, turn_at=ago(hours=2), since=ago(minutes=10))
    assert names(s) == SILENT
    s = session(timedelta(minutes=30), state=state, turn_at=ago(minutes=119), since=ago(minutes=10))
    assert names(s) == NOTHING


def test_held_five_hours_and_back_idle_it_is_nudged_and_silent_only_twenty_minutes_after_the_try():
    s = session(timedelta(hours=5))
    assert names(s) == NUDGED
    assert names(tried(session(timedelta(hours=5)), ago_=timedelta(minutes=19))) == NUDGED  # tried, not yet in
    assert names(tried(session(timedelta(hours=5)), ago_=timedelta(minutes=20))) == SILENT
    # the run's third line went in a moment ago: it has its twenty minutes to answer, as the first two had
    assert names(tried(session(timedelta(hours=5)), ago_=timedelta(minutes=1), sent=3, went_in=True)) == NOTHING


@pytest.mark.parametrize(
    "fields",
    [
        {"pending": Pending(kind="permission", text="Bash")},
        {"pending": Pending(kind="question", text="which?")},
        {"subagents": 1, "subagent_at": ago(minutes=19)},
        {"shells": [{"pid": 1, "since": ago(hours=1)}], "shells_at": ago(minutes=30)},
        {"gated": {"profile": "p"}},
        {"stop_held": {"at": ago(hours=3)}},
        {"wind_down": {"at": ago(hours=3), "by": "person"}},
        {"moving": {"at": ago(hours=3), "from": "l1", "to": "l2"}},
        {"unattended": False},
    ],
)
def test_what_holds_a_holder_gives_it_neither_line_nor_silence(fields):
    assert names(session(timedelta(hours=3), **fields)) == NOTHING


def test_an_open_question_of_its_own_holds_it_and_its_close_starts_the_rest():
    s = session(timedelta(hours=3))
    s.outbox = [MailEntry(id="m1", from_="s1", to=["person"], at=ago(hours=3), kind="ask", text="?", about=TID)]
    h = holder_on(s, TID, NOW, open_ask=True)
    assert not h.nudge_due and not h.silent and not h.lost
    s.outbox[0].closed_at, s.outbox[0].closed_reason = ago(minutes=21), "replied"
    h = holder_on(s, TID, NOW)
    assert entry_act(s) == NUDGE and h.rest == NOW - timedelta(minutes=21)


def test_no_line_while_the_team_is_stopped_or_held_by_the_usage_gate():
    assert entry_act(session(timedelta(hours=1)), may_start=False) is None


def test_a_shell_seen_live_a_moment_ago_after_a_turn_three_hours_ago_is_neither_nudged_nor_silent():
    s = session(timedelta(hours=3), since=ago(hours=3), shells_at=ago(minutes=1))
    assert names(s) == NOTHING


def test_a_state_read_off_the_screen_gets_no_line_and_is_silent_at_two_hours():
    assert names(session(timedelta(hours=1), confidence="scraped")) == NOTHING
    assert names(session(timedelta(hours=2), confidence="scraped")) == SILENT


def test_a_node_at_another_build_reads_as_one_no_line_reaches():
    h = cannot_nudge(holder_on(session(timedelta(hours=2)), TID, NOW))
    record = {"stage": "build", "holder": "s1", "offers": 1, "waits": None, "entered_at": ago(hours=9)}
    assert choose(record, Reading(holder=h, may_start=True)) == Act("offer-again", "silent")
    assert choose(record, Reading(holder=cannot_nudge(holder_on(session(timedelta(hours=1)), TID, NOW)))) is None


def test_the_three_lines_name_their_work():
    assert stage_start.nudge_line("stage", "TD-3383", 20, "design").startswith(
        "[shiftlead] you have been idle 20 minutes and your stage is not ended: `TD-3383`, stage `design`. Carry on"
    )
    assert "your job is not ended: `pr-6153`." in stage_start.nudge_line("job", "pr-6153", 21)
    assert "your audit is not ended: `tests-audit`." in stage_start.nudge_line("audit", "tests-audit", 20)
    assert "`ao msg person`" in stage_start.nudge_line("audit", "tests-audit", 20)


# -- the second loss names an open pull request -------------------------------------------------------------------


@pytest.mark.parametrize(("pr", "state", "says"), [(6291, "open", True), (6291, None, True), (6291, "merged", False),
                                                   (6291, "closed", False), (None, None, False)])  # fmt: skip
def test_a_second_loss_names_an_open_pull_request(pr, state, says):
    got = stage_make.open_pr({"pr": pr}, state)
    assert got == (pr if says else None) and stage_make.pr_open(6291) == "Its pull request #6291 is open."


def test_a_jobs_second_loss_names_its_pull_request():
    pr_job = {"seat": "unheld-pull-requests", "object": "6153", "pr": None}
    assert stage_job.open_pr(pr_job, JobReading(live=True)) == 6153
    assert stage_job.open_pr(pr_job, JobReading(live=False)) is None
    board_job = {"seat": "board-answers", "object": "ab12cd34", "pr": 77}
    assert stage_job.open_pr(board_job, JobReading(own_pr="open")) == 77
    assert stage_job.open_pr(board_job, JobReading(own_pr="merged")) is None


# -- the record: the node's field ---------------------------------------------------------------------------------


def test_a_nodes_stage_nudge_stands_in_the_homes_record_after_the_merge():
    assert "stage_nudge" in NODE_OWNED
    home = session(timedelta(minutes=30))
    report = session(timedelta(minutes=30)).to_dict()
    report["stage_nudge"] = {"rest": ago(minutes=30), "tried_at": ago(minutes=5), "sent_at": ago(minutes=5), "sent": 1}
    apply_node(home, report)
    assert home.stage_nudge == report["stage_nudge"]
    assert holder_on(home, TID, NOW).nudged


# -- the host agent's `stage_nudge` -------------------------------------------------------------------------------


def _live(agent, **fields: Any) -> Session:
    s = Session(id="ao-w", name="build-td-7", kind="agent", adapter="claude-code", dir="/tmp", host=agent.host)
    s.state, s.confidence, s.unattended = "idle", "hook", True
    s.created = s.since = s.turn_at = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
    for k, v in fields.items():
        setattr(s, k, v)
    agent.sessions[s.id] = s
    return s


def _typer(agent, monkeypatch, typed: bool = True) -> list[str]:
    lines: list[str] = []

    async def send(s, text):
        lines.append(text)
        return typed

    monkeypatch.setattr(agent, "_policy_send", send)
    monkeypatch.setattr(agent, "_profile_gated", lambda *a, **k: False)
    return lines


async def test_the_host_types_once_records_the_try_and_spaces_a_second_session(agent, monkeypatch):
    await park_ticks(agent)
    lines = _typer(agent, monkeypatch)
    a = _live(agent)
    b = _live(agent, id="ao-v", name="build-td-8")
    agent.sessions["ao-v"] = b
    rest = stage_rest(a).isoformat()
    got = await agent.rpc_stage_nudge("ao-w", rest, "[shiftlead] carry on")
    assert got["answer"] == "sent" and lines == ["[shiftlead] carry on"]
    assert a.stage_nudge["rest"] == rest and a.stage_nudge["sent"] == 1 and a.stage_nudge["sent_at"]
    got = await agent.rpc_stage_nudge("ao-v", stage_rest(b).isoformat(), "x")
    assert got["answer"] == "later" and b.stage_nudge is None and len(lines) == 1  # `later` is no try
    agent._stage_nudged_at -= timedelta(minutes=1)
    assert (await agent.rpc_stage_nudge("ao-v", stage_rest(b).isoformat(), "x"))["answer"] == "sent"


async def test_a_composer_holding_text_answers_tried_and_the_try_is_kept(agent, monkeypatch):
    await park_ticks(agent)
    _typer(agent, monkeypatch, typed=False)
    a = _live(agent)
    rest = stage_rest(a).isoformat()
    assert (await agent.rpc_stage_nudge("ao-w", rest, "x"))["answer"] == "tried"
    first = a.stage_nudge["tried_at"]
    assert first and a.stage_nudge["sent_at"] is None and a.stage_nudge["sent"] == 0
    await agent.rpc_stage_nudge("ao-w", rest, "x")
    assert a.stage_nudge["tried_at"] == first  # the first try stands


async def test_a_record_that_moved_since_the_pass_read_it_is_left(agent, monkeypatch):
    await park_ticks(agent)
    lines = _typer(agent, monkeypatch)
    a = _live(agent)
    rest = stage_rest(a).isoformat()
    a.turn_at = datetime.now(UTC).isoformat()
    assert (await agent.rpc_stage_nudge("ao-w", rest, "x"))["answer"] == "left"
    assert lines == [] and a.stage_nudge is None


async def test_a_rest_from_the_homes_mail_later_than_its_last_turn_is_sent_not_left(agent, monkeypatch):
    await park_ticks(agent)
    _typer(agent, monkeypatch)
    a = _live(agent)
    closed = datetime.now(UTC) - timedelta(minutes=21)  # its question closed after its last turn, 30 minutes ago
    assert (await agent.rpc_stage_nudge("ao-w", stage_rest(a, closed).isoformat(), "x"))["answer"] == "sent"


async def test_a_session_cannot_send_a_stage_nudge(agent, monkeypatch):
    await park_ticks(agent)
    a = _live(agent)
    with pytest.raises(RpcError, match="stage_nudge"):
        await agent.rpc_stage_nudge("ao-w", stage_rest(a).isoformat(), "x", caller="ao-some-worker")


def _node_record(agent) -> Session:
    w = Session(id="ao-w", name="build-td-7", kind="agent", adapter="claude-code", dir="/tmp", host="node")
    w.unattended, w.state = True, "idle"
    agent.remote = {"node": {"ao-w": w}}
    return w


class Mux:
    def __init__(self, result) -> None:
        self.sent: list[dict] = []
        self.result = result

    async def request(self, name, timeout=None, **kw):
        self.sent.append(kw)
        return {"result": self.result, "record": None}


async def test_the_home_sends_it_to_a_node_at_its_build_and_skips_one_at_another(agent, monkeypatch):
    await park_ticks(agent)
    _node_record(agent)
    monkeypatch.setattr(containers, "home_build", lambda: "b1")
    mux = Mux({"id": "ao-w", "answer": "sent"})
    monkeypatch.setattr(agent, "_node_mux", lambda host: mux)
    agent.links["node"] = {"up": True, "build": "b1"}
    got = await agent._route_act("stage_nudge", {"id": "ao-w@node", "rest": ago(minutes=20), "line": "x"}, None, "node")
    assert got["answer"] == "sent" and mux.sent[-1]["rpc"] == "stage_nudge" and mux.sent[-1]["params"]["id"] == "ao-w"
    agent.links["node"] = {"up": True, "build": "b0"}
    got = await agent._route_act("stage_nudge", {"id": "ao-w@node", "rest": ago(minutes=20), "line": "x"}, None, "node")
    assert got == {"id": "ao-w@node", "answer": "left", "skipped": "build"} and len(mux.sent) == 1
    with pytest.raises(RpcError, match="stage_nudge"):
        await agent._route_act("stage_nudge", {"id": "ao-w@node", "rest": ago(minutes=20)}, "ao-mgr", "node")


async def test_a_node_takes_the_homes_stage_nudge_as_an_act(agent, monkeypatch):
    await park_ticks(agent)
    _typer(agent, monkeypatch)
    a = _live(agent)
    got = await agent._act(
        {"rpc": "stage_nudge", "params": {"id": "ao-w", "rest": stage_rest(a).isoformat(), "line": "x"}, "caller": None}
    )
    assert got["result"]["answer"] == "sent" and got["record"]["stage_nudge"]["sent"] == 1
