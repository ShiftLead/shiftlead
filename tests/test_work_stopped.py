"""Design §6 rule 3 *How a team stopped* (TD-781): `work.stopped_by` reads `by` from the team's ending alone, and
`wrapup_by` says whose wrap-up a record left after."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from conftest import park_ticks

from sessionorc import work
from sessionorc.agent_common import FINISHED_SETTLE
from sessionorc.models import Session

T0 = datetime(2026, 10, 16, 6, 0, tzinfo=UTC)


def _iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def _rec(name: str, team: str = "g", **kw) -> Session:
    base = dict(
        id=f"ao-t-{name}", name=name, kind="interactive", adapter="shell", dir="/tmp/x", state="exited",
        team=team, unattended=True, supervised=True, pane=False, lane=["free-pick"],
    )  # fmt: skip
    return Session(**{**base, **kw})


def _killed(by: str, at: datetime, why: str | None = None) -> dict:
    return {"how": "kill", "at": _iso(at), "by": by, **({"why": why} if why else {})}


# -- the reading --------------------------------------------------------------------------------------------


def test_a_team_stopped_by_the_person_the_stop_time_or_another():
    person = [_rec("m", ended=_killed("person", T0)), _rec("g1", ended=_killed("person", T0))]
    assert work.stopped_by(person) == {"by": "person", "at": T0.isoformat()}
    crash = [_rec("m", ended={"how": "pane", "at": _iso(T0), "code": 1}), _rec("g1", ended=_killed("ao-t-m", T0))]
    assert work.stopped_by(crash)["by"] == "other"
    clock = [_rec("m", ended=_killed("tick", T0, "stop time")), _rec("g1", ended=_killed("tick", T0, "stop time"))]
    assert work.stopped_by(clock)["by"] == "until"
    # a member that exited on its own after the stop time's wrap-up names nobody: the stop time's
    left = _rec("g1", ended={"how": "tool", "at": _iso(T0)}, wrapup_sent_at=_iso(T0 - timedelta(minutes=5)))
    assert work.stopped_by([left])["by"] == "until"


def test_by_is_read_from_the_teams_ending_alone():
    # the person closed a member a day before the stop time stopped the rest: `until`
    early = _rec("g1", state="closed", closer={"by": "person", "why": None, "at": _iso(T0 - timedelta(days=1))})
    clock = _rec("g2", ended=_killed("tick", T0, "stop time"))
    assert work.stopped_by([early, clock]) == {"by": "until", "at": T0.isoformat()}
    # within FINISHED_SETTLE of the last end, the person's word wins
    near = _rec("g1", state="closed", closer={"by": "person", "why": None, "at": _iso(T0 - FINISHED_SETTLE)})
    assert work.stopped_by([near, clock])["by"] == "person"
    # a superseded record the person closed is not the team's current crew
    old = _rec("g3", state="closed", closer={"by": "person", "at": _iso(T0)}, superseded_by="ao-t-g3b")
    assert work.stopped_by([old, clock])["by"] == "until"
    # a killed record Closed later keeps its kill's end: the Close's person does not override the stop time
    tidied = _rec(
        "g1",
        state="closed",
        ended=_killed("tick", T0, "stop time"),
        closer={"by": "person", "at": _iso(T0 + timedelta(hours=3))},
    )
    assert work.record_end(tidied) == _iso(T0)
    assert work.stopped_by([tidied]) == {"by": "until", "at": T0.isoformat()}


def test_a_wind_down_the_person_sent_reads_person_and_a_managers_does_not():
    gone = {"how": "tool", "at": _iso(T0)}
    mine = _rec("g1", ended=gone, wrapup_at=_iso(T0 - timedelta(minutes=3)), wrapup_by="person")
    assert work.stopped_by([mine])["by"] == "person"
    lead = _rec("g1", ended=gone, wrapup_at=_iso(T0 - timedelta(minutes=3)), wrapup_by="ao-t-manager")
    assert work.stopped_by([lead])["by"] == "other"
    # both a person's wrap-up and the stop time's: the later decides
    both = dict(ended=gone, wrapup_by="person")
    later = _rec(
        "g1", wrapup_at=_iso(T0 - timedelta(minutes=1)), wrapup_sent_at=_iso(T0 - timedelta(minutes=9)), **both
    )
    assert work.stopped_by([later])["by"] == "person"
    earlier = _rec(
        "g1", wrapup_at=_iso(T0 - timedelta(minutes=9)), wrapup_sent_at=_iso(T0 - timedelta(minutes=1)), **both
    )
    assert work.stopped_by([earlier])["by"] == "until"


async def test_a_wrap_up_stamps_who_sent_it_and_a_plain_send_clears_it(agent, monkeypatch):
    await park_ticks(agent)

    async def submit(*a, **k):
        return None, None

    monkeypatch.setattr(agent, "_submit", submit)
    agent.sessions["ao-t-w"] = s = _rec("w", adapter="claude-code", state="idle", pane=True)
    agent.sessions["ao-t-lead"] = _rec("lead", adapter="claude-code", state="idle", pane=True)
    await agent.rpc_send("ao-t-w", "wrap up", wrapup=True)
    assert s.wrapup_at and s.wrapup_by == "person"
    await agent.rpc_send("ao-t-w", "carry on")
    assert s.wrapup_at is None and s.wrapup_by is None
    await agent.rpc_send("ao-t-w", "wrap up", wrapup=True, caller="ao-t-lead")
    assert s.wrapup_by == "ao-t-lead"
