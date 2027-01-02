"""td-max's seat half, the readings (design §6 rule 3 *An extra seat*, §4.9 *A scaled seat holds its review stage*;
TD-1547 slice 1): rule 3's cause pass never fills an extra seat and the `asks` linger never closes one; and a seat's
extras' fills are a `FILL_CEILING` group apart from the seats sharing their controller."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from conftest import park_ticks

from sessionorc.agent_common import FILL_CEILING, SEAT_ASK_LINGER
from sessionorc.models import MailEntry, Session

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)


def _z(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def _seat(agent, name, state="closed", line=None, **kw) -> Session:
    s = Session(id=f"ao-x-{name}", name=name, kind="interactive", adapter="claude-code", dir=f"/w/{name}")
    s.seat, s.supervised, s.unattended, s.state, s.host = {"trigger": "asks"}, True, True, state, agent.host
    s.controllers = ["ao-x-mgr"]
    if line:
        s.scale = {"line": line}
    for k, v in kw.items():
        setattr(s, k, v)
    agent.sessions[s.id] = s
    return s


def _ask(to: Session, n: int = 1, pr: int | None = None, at: datetime = NOW) -> MailEntry:
    e = MailEntry(id=f"m-{to.name}-{n}", from_="ao-x-g1", to=[to.id], at=_z(at), kind="ask", text="read it")
    e.pr = pr
    to.inbox.append(e)
    return e


def _spy(agent, monkeypatch):
    calls: list[tuple[str, str]] = []

    async def fill(s, now, records):
        calls.append(("fill", s.id))

    async def close(sid, **kw):
        calls.append(("close", sid))

    monkeypatch.setattr(agent, "_fill", fill)
    monkeypatch.setattr(agent, "rpc_close", close)
    return calls


async def test_the_cause_pass_never_fills_an_extra_seat_and_fills_the_seat_itself(agent, monkeypatch):
    await park_ticks(agent)
    calls = _spy(agent, monkeypatch)
    own = _seat(agent, "tl")
    extra = _seat(agent, "tl-2", line="tl")
    _ask(own)
    _ask(extra)  # an ask left on a held extra is the mover's (a later slice), never rule 3's cause
    records = list(agent.sessions.values())
    await agent._seat_pass(extra, NOW, records)
    assert extra.seat_due is None and calls == []
    await agent._seat_pass(own, NOW, records)
    assert own.seat_due and own.seat_due["by"] == "asks" and calls == [("fill", own.id)]


async def test_the_asks_linger_never_closes_an_extra_seat(agent, monkeypatch):
    await park_ticks(agent)
    calls = _spy(agent, monkeypatch)
    idle = {"state": "idle", "confidence": "hook", "git": {"dirty": 0, "unpushed": 0}}
    since = _z(NOW - SEAT_ASK_LINGER - timedelta(minutes=5))
    own = _seat(agent, "tl", since=since, **idle)
    extra = _seat(agent, "tl-2", line="tl", since=since, **idle)
    records = list(agent.sessions.values())
    await agent._seat_pass(extra, NOW, records)
    assert calls == []  # past the linger, clean and idle: an extra stays open until a start needs its slot
    await agent._seat_pass(own, NOW, records)
    assert calls == [("close", own.id)]  # the seat's own record lingers and closes as it always has


async def test_a_seats_extras_fills_never_count_toward_its_own_fill_ceiling(agent, monkeypatch):
    await park_ticks(agent)
    replays: list[str] = []

    async def replay(s, *a, **kw):
        replays.append(s.id)

    monkeypatch.setattr(agent, "_replay", replay)
    own = _seat(agent, "tl", seat_due={"at": _z(NOW), "by": "asks"})
    fills = [{"at": _z(NOW - timedelta(minutes=i + 1)), "why": "fill"} for i in range(FILL_CEILING)]
    _seat(agent, "tl-2", line="tl", restarts=fills)  # a full hour of fills, the extras' own group
    await agent._fill(own, NOW, list(agent.sessions.values()))
    assert replays == [own.id] and own.restart_ceiling is None
    # the same fills on a fellow seat under the same controller are the group's, and refuse it
    _seat(agent, "audit", restarts=list(fills))
    replays.clear()
    await agent._fill(own, NOW, list(agent.sessions.values()))
    assert replays == [] and own.restart_ceiling and own.restart_ceiling["why"] == "fill"


async def test_an_idle_extra_seat_is_nudged_for_the_asks_waiting_on_it(agent):
    await park_ticks(agent)
    extra = _seat(agent, "tl-2", state="idle", line="tl", confidence="hook")
    assert agent._nudge_line(extra) is None
    _ask(extra)
    assert "1 questions waiting" in (agent._nudge_line(extra) or "")  # no `seat_due`, and still named
