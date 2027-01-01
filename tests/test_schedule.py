"""Design §6 *Schedule* (TD-133, TD-2065): a team start at a window's reset. The person's standing press is
`teams.<team>.schedule: {start: reset, login, window}`; at that login's account's reset the home sets the team's
started mark, once per reset. No schedule replays a record."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import paths
from sessionorc import settings as settings_mod
from sessionorc.agent_common import SCHEDULE_ASK_PAUSE, SCHEDULE_LATE
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import Session

DECLARED = {"at": "2026-09-28T06:56:00Z", "why": "nothing pickable"}
RULE = {"start": "reset", "profile": "grind", "window": "week"}


def _iso(t: datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rec(name: str, **kw) -> Session:
    base = dict(
        id=f"ao-t-{name}", name=name, kind="interactive", adapter="agentshell", dir="/tmp/x", state="closed",
        team="g", unattended=True, supervised=True, out_of_work=DECLARED, lane=["free-pick"], profile="grind",
    )  # fmt: skip
    return Session(**{**base, **kw})


class _Replays:
    """`_replay` stood in for: what the pass would start, in order, with its arguments."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict, dict]] = []

    async def __call__(self, s, why, *, mark=None, **extra):
        self.calls.append((s.name, why, mark or {}, extra))


def _team(agent, *recs: Session) -> None:
    for r in recs:
        r.host = agent.host
        agent.sessions[r.id] = r
        paths.launch_dir().mkdir(parents=True, exist_ok=True)
        (paths.launch_dir() / f"{r.id}.json").write_text(json.dumps({"name": r.id}), encoding="utf-8")


def _reading(agent, resets: datetime | None) -> None:
    w = {"label": "week", "pct": 12}
    if resets is not None:
        w["resets"] = _iso(resets)
    agent._usage["grind"] = {"windows": [w]}


def _rec_of(agent) -> dict:
    return (agent._host_rec.get("teams") or {}).get("g") or {}


async def _setup(agent, monkeypatch, *recs: Session) -> _Replays:
    await park_ticks(agent)
    settings_mod.save({"teams": {"g": {"schedule": RULE, "on_work": "off"}}})
    replays = _Replays()
    monkeypatch.setattr(agent, "_replay", replays)
    _team(agent, *recs)
    return replays


async def test_set_settings_checks_a_schedules_window_and_the_read_says_when_it_starts(agent):
    """TD-133 slice 2 (§4.7 `ao schedule`): the window is checked against the profile's reading as
    `ao gate`'s labels are — refused naming the reported ones, `unchecked` with no reading — and the
    `settings` read gives each scheduled team `starts`: the tick's `schedule_next`, else the reading's reset."""
    await park_ticks(agent)
    async with LocalClient() as person:
        got = await person.call("set_settings", teams={"g": {"schedule": RULE}})
        assert got["unchecked"] is True and got["teams"]["g"]["schedule"] == RULE
        assert (await person.call("settings"))["teams"]["g"]["starts"] == {"at": None}
        reset = datetime.now(UTC) + timedelta(days=2)
        _reading(agent, reset)
        with pytest.raises(AgentError, match="profile grind reports no window 5h: its windows are week"):
            await person.call("set_settings", teams={"g": {"schedule": {**RULE, "window": "5h"}}})
        assert settings_mod.teams(settings_mod.load())["g"]["schedule"] == RULE  # refused before the write
        got = await person.call("set_settings", teams={"g": {"schedule": RULE}})
        assert "unchecked" not in got and got["teams"]["g"]["starts"] == {"at": _iso(reset)}  # the reply says it too
        assert (await person.call("settings"))["teams"]["g"]["starts"] == {"at": _iso(reset)}
        held = _iso(datetime.now(UTC) - timedelta(minutes=5))
        agent._host_rec["teams"] = {"g": {"schedule_next": {**RULE, "at": held, "held": True}}}
        assert (await person.call("settings"))["teams"]["g"]["starts"] == {"at": held, "held": "link"}
        agent._host_rec["teams"] = {"g": {"schedule_next": {"profile": "grind", "window": "5h", "at": held}}}
        assert (await person.call("settings"))["teams"]["g"]["starts"] == {"at": _iso(reset)}  # another rule's
        _reading(agent, datetime.now(UTC) - timedelta(hours=1))  # a reset passed and not yet rolled
        agent._host_rec["teams"] = {}
        assert (await person.call("settings"))["teams"]["g"]["starts"] == {"at": None}
        agent._usage["grind"] = {"windows": [{"label": "week", "resets": "2099-01-01T07:00:00"}]}  # no offset
        agent._host_rec["teams"] = "x"  # a malformed host record: the read still answers
        assert (await person.call("settings"))["teams"]["g"]["starts"] == {"at": None}
        agent._usage["grind"] = {"windows": [{"label": "week", "resets": "2099-01-01T08:00:00+01:00"}]}
        assert (await person.call("settings"))["teams"]["g"]["starts"] == {"at": "2099-01-01T07:00:00Z"}
        agent._host_rec["teams"] = {}


async def test_the_settings_read_answers_each_named_profiles_window_labels(agent):
    """TD-1346 (§4.5a *Settings page: Teams*): the page passes the profile names it read from `profiles.yml`
    and the `settings` read answers `labels`, each to the labels of the reading the gate judges it by, in
    the reading's order; a profile with none answers `[]`; no `profiles`, or not a list of names, no key."""
    await park_ticks(agent)
    agent._usage.clear()
    agent._usage["grind"] = {"windows": [{"label": "5h", "pct": 3}, {"label": "week", "pct": 12}, "junk"]}
    async with LocalClient() as person:
        got = await person.call("settings", profiles=["grind", "fresh"])
        assert got["labels"] == {"grind": ["5h", "week"], "fresh": []}
        assert "labels" not in await person.call("settings")
        assert "labels" not in await person.call("settings", profiles="grind")
        assert "labels" not in await person.call("settings", profiles=["grind", 3])


LOGIN_RULE = {"start": "reset", "login": "claude-code:a", "window": "week"}


def test_a_login_rule_is_a_switched_teams_alone():
    """§4.9d *When it runs* (TD-2091): a team that is not switched still needs its profile."""
    assert settings_mod.parse_team({"schedule": LOGIN_RULE}, switched=True) == {"schedule": LOGIN_RULE}
    no_login = {"start": "reset", "window": "week"}
    assert settings_mod.parse_team({"schedule": no_login}, switched=True) == {"schedule": no_login}
    blank = {**no_login, "login": ""}  # what the page sends for a rule on an empty login list
    assert settings_mod.parse_team({"schedule": blank}, switched=True) == {"schedule": no_login}
    for bad in (LOGIN_RULE, no_login):
        with pytest.raises(ValueError):
            settings_mod.parse_team({"schedule": bad})
    with pytest.raises(ValueError):
        settings_mod.parse_team({"schedule": RULE}, switched=True)
    doc = {"teams": {"sw": {"repo": "r", "schedule": LOGIN_RULE}, "old": {"schedule": LOGIN_RULE, "reserve": 3}}}
    assert settings_mod.teams(doc) == {"sw": {"schedule": LOGIN_RULE}, "old": {"reserve": 3}}


async def test_a_login_is_checked_when_saved_and_a_stale_one_stands(agent, monkeypatch):
    """Saved: in the list, not metered, a reported window. Read after the list moved: kept (TD-2091's ruling)."""
    await park_ticks(agent)
    here = agent.host
    entry = {"repo": "r", "host": here, "logins": ["claude-code:a", "claude-code:m"]}
    settings_mod.save({"teams": {"sw": {**entry}}})
    held = {"claude-code:a": {"account": "claude-code:acct"}, "claude-code:m": {"billing": "metered"}}
    monkeypatch.setattr("sessionorc.logins.load", lambda *_a: {"logins": held, "forgotten": {}})
    agent._usage_acct["claude-code:acct"] = {"windows": [{"label": "week", "pct": 1}]}
    async with LocalClient(paths.socket_path(), caller=None) as person:
        got = await person.call("set_settings", teams={"sw": {"schedule": LOGIN_RULE}})
        assert got["teams"]["sw"]["schedule"] == LOGIN_RULE and not got.get("unchecked")
        for rule, word in (
            ({**LOGIN_RULE, "login": "claude-code:z"}, "not in sw's logins"),
            ({**LOGIN_RULE, "login": "claude-code:m"}, "metered"),
            ({**LOGIN_RULE, "window": "5h"}, "reports no window"),
            (RULE, "names a login"),
        ):
            with pytest.raises(AgentError, match=word):
                await person.call("set_settings", teams={"sw": {"schedule": rule}})
    doc = settings_mod.load()
    doc["teams"]["sw"]["logins"] = ["claude-code:m"]
    settings_mod.save(doc)
    assert settings_mod.teams(settings_mod.load())["sw"]["schedule"] == LOGIN_RULE


async def test_a_nodes_team_cannot_save_a_schedule(agent):
    await park_ticks(agent)
    settings_mod.save({"teams": {"sw": {"repo": "r", "host": "elsewhere", "logins": ["claude-code:a"]}}})
    async with LocalClient(paths.socket_path(), caller=None) as person:
        with pytest.raises(AgentError, match="not for a team on a node"):
            await person.call("set_settings", teams={"sw": {"schedule": LOGIN_RULE}})


async def test_a_login_rule_fires_nothing_before_the_cut_over(agent, monkeypatch):
    replays = await _setup(agent, monkeypatch, _rec("w"))
    settings_mod.save({"teams": {"g": {"repo": "r", "schedule": LOGIN_RULE}}})
    _reading(agent, datetime.now(UTC) - timedelta(minutes=1))
    await agent._schedules(datetime.now(UTC))
    assert replays.calls == [] and "schedule_next" not in _rec_of(agent)


SW_HELD = {
    "claude-code:a": {"account": "claude-code:acct"},
    "claude-code:b": {},
    "claude-code:m": {"billing": "metered"},
}


async def _switched(agent, monkeypatch, logins_=("claude-code:a", "claude-code:b"), rule=LOGIN_RULE) -> _Replays:
    """A switched team `g` after the cut-over, its schedule on a login (§6 *Schedule*, *After the cut-over*)."""
    replays = await _setup(agent, monkeypatch, _rec("w"))
    entry = {"repo": "r", "host": agent.host, "logins": list(logins_), "schedule": rule}
    settings_mod.save({"cut_over": "2026-12-01", "teams": {"g": entry}})
    agent._read_cut_over()
    monkeypatch.setattr("sessionorc.logins.load", lambda *_a: {"logins": SW_HELD, "forgotten": {}})
    return replays


def _acct(agent, key: str, resets: datetime) -> None:
    agent._usage_acct[key] = {"windows": [{"label": "week", "pct": 3, "resets": _iso(resets)}]}


async def _answered(agent, now: datetime) -> None:
    """A switched team's reset over two ticks: the homes' files are asked on the first, their answer applied on the
    next (§6 *Schedule*)."""
    await agent._schedules(now)
    if asks := [task for _, task in agent._schedule_asks.values()]:
        await asyncio.wait(asks)
        await agent._schedules(now)


async def test_a_switched_teams_reset_sets_its_started_mark_once_and_replays_nothing(agent, monkeypatch):
    """TD-2065: at its login's account's reset the schedule starts a team never started (no `stopped`) by its mark."""
    replays = await _switched(agent, monkeypatch)
    now = datetime.now(UTC)
    _acct(agent, "claude-code:acct", now + timedelta(hours=1))
    await _answered(agent, now)
    rec = _rec_of(agent)
    assert "started" not in rec and rec["schedule_next"]["login"] == "claude-code:a"
    assert agent._schedule_starts("g", LOGIN_RULE, now) == {"at": rec["schedule_next"]["at"]}
    later = now + timedelta(hours=1, minutes=2)
    await _answered(agent, later)
    rec = _rec_of(agent)
    assert rec["started"]["by"] == "schedule" and rec["schedule_fired"] == _iso(now + timedelta(hours=1))
    assert replays.calls == [], "a switched team is started by its mark, never by a replay"
    assert json.loads(paths.host_file().read_text())["teams"]["g"]["started"]["by"] == "schedule"
    agent._host_rec["teams"]["g"].pop("started")
    await _answered(agent, later)
    assert "started" not in _rec_of(agent), "once per reset"


@pytest.mark.parametrize(("stopped", "starts"), [({"by": "until"}, True), ({"by": "person"}, False)])
async def test_the_reset_starts_a_team_its_stop_time_stopped_and_never_one_the_person_wound_down(
    agent, monkeypatch, stopped, starts
):
    await _switched(agent, monkeypatch)
    now = datetime.now(UTC)
    agent._host_rec.setdefault("teams", {})["g"] = {"stopped": {"at": _iso(now - timedelta(days=1)), **stopped}}
    _acct(agent, "claude-code:acct", now - timedelta(minutes=1))
    await _answered(agent, now)
    rec = _rec_of(agent)
    assert ("started" in rec) is starts and ("stopped" in rec) is not starts
    assert rec["schedule_fired"] == _iso(now - timedelta(minutes=1)), "either way the reset counts as fired"


async def test_a_rule_whose_login_left_the_list_reads_the_first_and_a_metered_or_empty_list_starts_nothing(
    agent, monkeypatch
):
    now, gone = datetime.now(UTC), {**LOGIN_RULE, "login": "x:gone"}
    await _switched(agent, monkeypatch, logins_=("claude-code:b", "claude-code:a"), rule=gone)
    _acct(agent, "claude-code:b", now - timedelta(minutes=1))
    await _answered(agent, now)
    assert _rec_of(agent)["started"]["by"] == "schedule"
    for order in (("claude-code:m", "claude-code:a"), ()):
        agent._host_rec.get("teams", {}).pop("g", None)
        await _switched(agent, monkeypatch, logins_=order, rule=gone)  # the first is read: metered, or none
        _acct(agent, "claude-code:acct", now - timedelta(minutes=1))
        agent._usage_acct["claude-code:m"] = agent._usage_acct["claude-code:acct"]
        await _answered(agent, now)
        assert "started" not in _rec_of(agent) and "schedule_fired" not in _rec_of(agent), order
        assert agent._schedule_starts("g", gone, now) == {"at": None}


async def test_the_rules_own_login_is_read_where_it_is_in_the_list_and_a_started_team_is_left(agent, monkeypatch):
    """The named login, not the first, while it is in the list; a reset on a started team leaves its mark as it was."""
    await _switched(agent, monkeypatch, logins_=("claude-code:b", "claude-code:a"))
    now = datetime.now(UTC)
    _acct(agent, "claude-code:acct", now - timedelta(minutes=1))  # `a`'s account alone has a reading
    since = {"since": _iso(now - timedelta(days=2)), "by": "person"}
    agent._host_rec.setdefault("teams", {})["g"] = {"started": dict(since)}
    await _answered(agent, now)
    rec = _rec_of(agent)
    assert rec["started"] == since and rec["schedule_fired"] == _iso(now - timedelta(minutes=1))


@pytest.mark.first_shape
async def test_a_login_rule_answers_no_next_reset_before_the_cut_over(agent, monkeypatch):
    await _switched(agent, monkeypatch)
    _acct(agent, "claude-code:acct", datetime.now(UTC) + timedelta(hours=1))
    assert agent._schedule_starts("g", LOGIN_RULE, datetime.now(UTC))["at"]
    doc = settings_mod.load()
    doc.pop("cut_over")
    settings_mod.save(doc)
    assert agent._schedule_starts("g", LOGIN_RULE, datetime.now(UTC)) == {"at": None}


UNSERVED = {"ok": False, "lacks": [{"key": "gate", "words": "unserved: no gate (no scripts/check_cadence.py) — cure"}]}


async def test_the_reset_leaves_a_team_whose_repo_reads_unserved_alone_and_counts_as_fired(agent, monkeypatch):
    """§4.9d *A team whose repo is unserved is not started*, §6 *Schedule* (TD-2936): no started mark at the reset
    while the home reads the team's repo unserved; the next reset after it reads served starts it."""
    await _switched(agent, monkeypatch)
    agent._repos["/x/r"] = {"name": "r", "seams": {"serve": UNSERVED}}
    now = datetime.now(UTC)
    _acct(agent, "claude-code:acct", now - timedelta(minutes=1))
    await _answered(agent, now)
    rec = _rec_of(agent)
    assert "started" not in rec and rec["schedule_fired"] == _iso(now - timedelta(minutes=1))
    agent._repos["/x/r"] = {"name": "r", "seams": {"serve": {"ok": True, "lacks": []}}}
    _acct(agent, "claude-code:acct", now + timedelta(minutes=1))
    await _answered(agent, now + timedelta(minutes=2))
    assert _rec_of(agent)["started"]["by"] == "schedule"


@pytest.mark.parametrize(("how", "held"), [("wait-branch", "branch"), ("wait-check", "check")])
async def test_the_homes_files_not_answering_holds_the_reset_to_the_next_tick(agent, monkeypatch, how, held):
    """§6 *Schedule*, §4.4c (TD-3956): a start the homes' files could not answer is tried again, the same reset,
    however long after; a refusal that waiting does not end counts it fired."""
    await _switched(agent, monkeypatch)
    answers: list = [(how, "origin away"), (how, "origin away"), None]

    async def asked(_team, _repo):
        return answers.pop(0)

    monkeypatch.setattr(agent, "_schedule_homes", asked)
    now = datetime.now(UTC)
    reset = now - timedelta(minutes=1)
    _acct(agent, "claude-code:acct", reset)
    await _answered(agent, now)
    rec = _rec_of(agent)
    assert "started" not in rec and "schedule_fired" not in rec
    assert rec["schedule_next"]["held"] == held
    assert agent._schedule_starts("g", LOGIN_RULE, now)["held"] == held, "the pages are told which wait it is"
    await _answered(agent, now + SCHEDULE_LATE)
    await _answered(agent, now + SCHEDULE_LATE * 2)
    rec = _rec_of(agent)
    assert rec["started"]["by"] == "schedule" and rec["schedule_fired"] == _iso(reset) and not answers


async def test_the_tick_never_waits_for_the_homes_files_and_asks_them_once(agent, monkeypatch):
    """§6 *Schedule* (TD-3956): an origin that never answers holds the reset and no tick, with one ask a team."""
    await _switched(agent, monkeypatch)
    asks: list[str] = []
    answer = asyncio.Event()

    async def asked(team, _repo):
        asks.append(team)
        await answer.wait()

    monkeypatch.setattr(agent, "_schedule_homes", asked)
    now = datetime.now(UTC)
    _acct(agent, "claude-code:acct", now - timedelta(minutes=1))
    for minutes in (0, 5, 10):
        await asyncio.wait_for(agent._schedules(now + timedelta(minutes=minutes)), 5)
        await asyncio.sleep(0)
        rec = _rec_of(agent)
        assert rec["schedule_next"]["held"] == "branch" and "schedule_fired" not in rec and "started" not in rec
    assert asks == ["g"]
    answer.set()
    await asyncio.wait([task for _, task in agent._schedule_asks.values()])
    assert "started" not in _rec_of(agent), "a later tick applies the answer"
    await agent._schedules(now + timedelta(minutes=11))
    assert _rec_of(agent)["started"]["by"] == "schedule"


async def test_the_homes_files_are_asked_again_no_sooner_than_a_pause_after_a_wait(agent, monkeypatch):
    await _switched(agent, monkeypatch)
    asks: list[str] = []

    async def asked(team, _repo):
        asks.append(team)
        return "wait-check", "checking"

    monkeypatch.setattr(agent, "_schedule_homes", asked)
    now = datetime.now(UTC)
    _acct(agent, "claude-code:acct", now - timedelta(minutes=1))
    await _answered(agent, now)
    await _answered(agent, now + SCHEDULE_ASK_PAUSE - timedelta(seconds=1))
    assert len(asks) == 1 and _rec_of(agent)["schedule_next"]["held"] == "check"
    await _answered(agent, now + SCHEDULE_ASK_PAUSE)
    assert len(asks) == 2


@pytest.mark.parametrize("started", [True, False])
@pytest.mark.parametrize("how", [None, ("wait-branch", "origin away")])
async def test_an_answer_is_applied_to_the_record_as_it_stands_then(agent, monkeypatch, started, how):
    """A Start or a Wind down pressed while the homes' files are asked stands, whatever they answer."""
    await _switched(agent, monkeypatch)
    answer = asyncio.Event()

    async def asked(_team, _repo):
        await answer.wait()
        return how

    monkeypatch.setattr(agent, "_schedule_homes", asked)
    now = datetime.now(UTC)
    _acct(agent, "claude-code:acct", now - timedelta(minutes=1))
    await agent._schedules(now)
    pressed = {"since": _iso(now), "by": "person"} if started else {"at": _iso(now), "by": "person"}
    mark = "started" if started else "stopped"
    agent._host_rec["teams"]["g"][mark] = pressed
    answer.set()
    await _answered(agent, now)
    rec = _rec_of(agent)
    assert rec[mark] == pressed and ("started" in rec) is started
    assert rec["schedule_fired"] == _iso(now - timedelta(minutes=1))


async def test_a_refusal_of_the_homes_files_leaves_the_team_and_counts_the_reset(agent, monkeypatch):
    await _switched(agent, monkeypatch)

    async def asked(_team, _repo):
        return "left", "already has a team g"

    monkeypatch.setattr(agent, "_schedule_homes", asked)
    now = datetime.now(UTC)
    _acct(agent, "claude-code:acct", now - timedelta(minutes=1))
    await _answered(agent, now)
    rec = _rec_of(agent)
    assert "started" not in rec and rec["schedule_fired"] == _iso(now - timedelta(minutes=1))
