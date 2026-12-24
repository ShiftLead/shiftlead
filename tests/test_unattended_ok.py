"""Design §4.3 *Unattended work needs a usage reading and a limit* (TD-3612): a tool that lacks either runs
unattended only with the person's OK, `unattended_ok`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from _stubs import AgentShellStub
from test_cli_teams import world  # noqa: F401  (the fixture)

from sessionorc import adapters, settings, teamstore
from sessionorc.client import AgentError, LocalClient
from shiftlead import cure, unattended


def _stub(monkeypatch: pytest.MonkeyPatch, **attrs) -> None:
    for key, value in attrs.items():
        monkeypatch.setattr(AgentShellStub, key, value, raising=False)


LACKS_BOTH = {"usage": object(), "limited": object()}


def _ok(*lacks: str) -> None:
    doc = settings.load()
    doc["unattended_ok"] = {"agentshell": {k: "2026-12-22" for k in lacks}}
    settings.save(doc)


def test_what_a_tool_lacks_and_what_covers_it(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub(monkeypatch, gaps=LACKS_BOTH)
    assert adapters.tool_lacks("agentshell") == ["usage", "limited"]
    assert adapters.tool_lacks("shell") == []
    _stub(monkeypatch, gaps=None)  # an adapter with no `gaps` lacks both where it has no `usage_for`
    assert adapters.tool_lacks("agentshell") == ["usage", "limited"]
    _stub(monkeypatch, usage_for=lambda self, profile: None)
    assert adapters.tool_lacks("agentshell") == []
    both = ["usage", "limited"]
    doc = {"unattended_ok": {"agentshell": {"usage": "2026-12-22"}}}
    assert adapters.unallowed("agentshell", both, doc) == ["limited"]
    doc["unattended_ok"]["agentshell"]["limited"] = "2026-12-22"
    assert adapters.unallowed("agentshell", ["usage"], doc) == []
    assert adapters.unallowed("agentshell", both, doc) == []


@pytest.mark.parametrize(
    "missing, reason",
    [
        (["usage"], "ShiftLead cannot read its usage."),
        (["usage", "limited"], "ShiftLead cannot read its usage or tell when it has met its limit."),
        (["limited"], "ShiftLead cannot tell when it has met its limit."),
    ],
)
def test_the_refusal_in_each_case(missing: list[str], reason: str) -> None:
    said = adapters.unattended_refusal("agentshell", missing)
    assert said == (
        f"Shell cannot run unattended here until you allow it: {reason} "
        "Allow it on Tools, or `ao tools allow agentshell`."
    )


async def test_create_resume_and_set_mode_need_the_ok(agent, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    _stub(monkeypatch, gaps=LACKS_BOTH)
    async with LocalClient() as c:
        d = tmp_path / "w"
        d.mkdir()
        before = set(agent.sessions)
        for extra in ({}, {"resume": "abc"}, {"start_at": "2099-01-01T00:00:00Z"}):
            with pytest.raises(AgentError, match="cannot run unattended here until you allow it"):
                await c.call("create", name="u", dir=str(d), adapter="agentshell", unattended=True, **extra)
        assert set(agent.sessions) == before  # refused before anything is made
        s = await c.call("create", name="i", dir=str(d), adapter="agentshell")  # interactive: never asked
        with pytest.raises(AgentError, match="cannot run unattended here"):
            await c.call("set_mode", id=s["id"], unattended=True)
        _ok("usage")  # an OK for usage alone does not cover a tool that also lacks limited
        with pytest.raises(AgentError, match="cannot tell when it has met its limit"):
            await c.call("set_mode", id=s["id"], unattended=True)
        _ok("usage", "limited")
        assert (await c.call("set_mode", id=s["id"], unattended=True))["unattended"]
        got = await c.call("name_check", dir=str(d), name="n", repo=str(d), adapter="agentshell", unattended=True)
        assert not got.get("refused")
        _ok()
        got = await c.call("name_check", dir=str(d), name="n", repo=str(d), adapter="agentshell", unattended=True)
        assert "cannot run unattended here" in got["refused"]
        d2 = tmp_path / "w2"
        d2.mkdir()
        await c.call("create", name="sh", dir=str(d2), adapter="shell")


async def test_the_setting(agent, monkeypatch: pytest.MonkeyPatch) -> None:
    _stub(monkeypatch, gaps=LACKS_BOTH)
    async with LocalClient() as c:
        put = lambda **kw: c.call("set_settings", unattended_ok={"tool": "agentshell", **kw})  # noqa: E731
        with pytest.raises(AgentError, match="now lacks usage and limited"):
            await put(lacks=["usage"])
        with pytest.raises(AgentError, match="has an adapter"):
            await c.call("set_settings", unattended_ok={"tool": "nothing", "lacks": ["usage"]})
        with pytest.raises(AgentError, match="lacks nothing"):
            await c.call("set_settings", unattended_ok={"tool": "claude-code", "lacks": ["usage"]})
        with pytest.raises(AgentError):
            await c.call("set_settings", unattended_ok={"tool": "agentshell", "lacks": ["usage"]}, caller="ao-x-y")
        _ok("usage")
        got = await put(lacks=["usage", "limited"])
        held = got["unattended_ok"]["agentshell"]
        assert held["usage"] == "2026-12-22" and held["limited"] != "2026-12-22"  # one already allowed keeps its day
        read = (await c.call("settings"))["unattended"]["agentshell"]
        assert read["ok"] == held and read["lacks"]["usage"]
        assert (await put(lacks=[]))["unattended_ok"] == {}


async def test_a_node_whose_adapter_lacks_usage_alone(agent, monkeypatch: pytest.MonkeyPatch) -> None:
    async with LocalClient() as c:
        agent._node_tools["laptop"] = {
            "read": {"tools": [{"adapter": "agentshell", "unattended": {"lacks": {"usage": ["laptop"]}}}]}
        }
        assert agent._lacks_by_tool()["agentshell"] == {"usage": ["laptop"], "limited": []}
        agent._node_tools["old"] = {"read": {"tools": [{"adapter": "agentshell"}]}}  # no `unattended`: adds nothing
        got = await c.call("set_settings", unattended_ok={"tool": "agentshell", "lacks": ["usage"]})
        assert list(got["unattended_ok"]["agentshell"]) == ["usage"]


def _read(lacks_at: str, ok: dict) -> dict:
    return {
        "host": "kmaster",
        "tools": [
            {
                "adapter": "gemini",
                "unattended": {"lacks": {"usage": [lacks_at], "limited": []}, "ok": ok},
                "accounts": [{"key": "gemini:a", "models": {"families": ["pro"]}}],
                "logins": [{"name": "g", "state": "signed_in", "account": "gemini:a"}],
            },
            {
                "adapter": "claude-code",
                "unattended": {"lacks": {"usage": [], "limited": []}, "ok": {}},
                "accounts": [{"key": "claude-code:a", "models": {"families": ["pro"]}}],
                "logins": [{"name": "m", "state": "signed_in", "account": "claude-code:a"}],
            },
        ],
    }


def test_the_pick_passes_over_a_login_that_needs_the_ok() -> None:
    rows = teamstore.login_rows(_read("kmaster", {}), {})
    order = ["gemini:g", "claude-code:m"]
    assert teamstore.pick(order, "pro", rows)["login"] == "claude-code:m"
    assert teamstore.pick(["gemini:g"], "pro", rows)["state"] == "none"
    assert teamstore.cannot_run("t", "f", ["pro"], ["gemini:g"], rows)
    assert teamstore.reasons(order, rows)["gemini:g"] == "needs your OK on Tools"
    # a running session on it is neither moved nor stopped by a withdrawal
    assert teamstore.next_login(order, "gemini:g", "pro", rows) is None
    # with the OK, and where only another host lacks it, the login is picked
    for read in (_read("kmaster", {"usage": "2026-12-22"}), _read("laptop", {})):
        assert teamstore.pick(order, "pro", teamstore.login_rows(read, {}))["login"] == "gemini:g"


def test_the_cure_names_the_ok() -> None:
    rows = teamstore.login_rows(_read("kmaster", {}), {})
    got = cure.read(["gemini:g"], "pro", teamstore.HostLogins("kmaster", rows, {"host": "kmaster"}), node=False)
    assert [x["kind"] for x in got["logins"]] == ["allow"]
    assert "which needs your OK to run unattended: ao tools allow gemini" in cure.words(got)


def test_the_cli_lines() -> None:
    said = {"lacks": {"usage": ["kmaster"], "limited": []}, "ok": {}}
    assert unattended.line(said, "kmaster", "gemini") == (
        "Not run unattended: ShiftLead cannot read its usage, so nothing pauses it before its limit · "
        "`ao tools allow gemini`"
    )
    said["ok"] = {"usage": "2026-12-22"}
    assert unattended.line(said, "kmaster", "gemini") == (
        "Runs unattended without a usage reading · you allowed it 22 Dec · `ao tools disallow gemini`"
    )
    node = {"lacks": {"usage": ["laptop"], "limited": []}, "ok": {}}
    assert unattended.line(node, "kmaster", "gemini").startswith("Not run unattended on laptop: ")
    assert unattended.line({"lacks": {"usage": [], "limited": []}}, "kmaster", "x") == ""
    rec = {"adapter": "gemini", "unattended": True, "state": "exited", "tool_lacks": ["usage"]}
    assert unattended.status_line(rec, {}).endswith("needs your OK to run unattended: `ao tools allow gemini`")
    assert unattended.status_line(rec, {"gemini": {"usage": "2026-12-22"}}) == ""
    assert unattended.status_line(rec | {"state": "closed"}, {}) == ""


# the tick and the person's restart ask before they close (§4.3 *A restart asks before it closes*)


async def test_no_restart_is_made_until_the_ok(agent, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_tmux_server_outside_unit import _idle_member, _pane

    s = await _idle_member(agent, tmp_path, "t")
    s.unattended = True
    _stub(monkeypatch, gaps=LACKS_BOTH)
    now = datetime.now(UTC)
    s.restart_wanted = {"at": now.isoformat().replace("+00:00", "Z"), "why": "context bound"}
    before = list(s.restarts)
    with pytest.raises(AgentError, match="cannot run unattended here"):
        async with LocalClient() as c:
            await c.call("restart", id=s.id)  # the person's Restart
    await agent._wanted_restart(s, now)  # the changed-brief, lost-brief and lapsed-cache restarts share its test
    await agent._replay(s, "crash", keep_mail=True)
    assert await agent._start_refused(s) and await agent._start_refused(s, "agentshell")
    assert not await agent._start_refused(s, "")  # a list: the pick tests it
    assert s.state == "idle" and await _pane(agent, s.id) and s.restarts == before and not s.restart_ceiling
    # a node's record: the home reads the node's word, `tool_lacks`, not its own adapter
    _stub(monkeypatch, gaps={})
    s.host, s.tool_lacks = "node1", ["usage"]
    monkeypatch.setitem(agent._link_muxes, "node1", object())
    assert agent._ok_missing(s) == ["usage"] and await agent._start_refused(s)
    _ok("usage")
    assert not await agent._start_refused(s)
    s.host, s.tool_lacks = agent.host, []
    _ok()
    _stub(monkeypatch, gaps=LACKS_BOTH)
    _ok("usage", "limited")  # the tick after the OK makes the one still due
    await agent._wanted_restart(s, now)
    assert agent.sessions[s.id] is not s and [r["why"] for r in agent.sessions[s.id].restarts] == ["wanted"]
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


async def test_a_schedule_and_rule_8_wait_whole_as_ok(agent, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    import test_schedule as ts
    import test_work_start as tw
    from conftest import park_ticks

    await park_ticks(agent)
    _stub(monkeypatch, gaps=LACKS_BOTH)
    rec = ts._rec("grinder-ao-1")
    rec.adapter, rec.unattended = "agentshell", True
    replays = await ts._setup(agent, monkeypatch, rec)
    now = datetime.now(UTC)
    past = now - timedelta(minutes=2)
    ts._reading(agent, past + timedelta(days=7))
    agent._host_rec.setdefault("teams", {})["g"] = {
        "schedule_next": {"profile": "grind", "window": "week", "at": ts._iso(past)}
    }
    await agent._schedules(now)
    nxt = ts._rec_of(agent)["schedule_next"]
    assert replays.calls == [] and nxt["held"] == "ok" and nxt["adapter"] == "agentshell"
    starts = agent._schedule_starts("g", {"start": "reset", "profile": "grind", "window": "week"}, now)
    assert starts == {"at": ts._iso(past), "held": "ok", "adapter": "agentshell"}
    from shiftlead import cli

    assert cli._schedule_words({"schedule": {"window": "week"}, "starts": starts}).endswith(
        "(held for your OK on Shell)"
    )

    settings.save({"teams": {"h": {"on_work": "start"}}})
    member = tw._rec("grinder-ao-2")
    member.team, member.adapter, member.unattended = "h", "agentshell", True
    works = tw._Replays()
    monkeypatch.setattr(agent, "_replay", works)
    later = await tw._settled(agent, tmp_path, member)
    await agent._work_marks(later)
    held = agent._host_rec["teams"]["h"]["work_waiting"]["held"]
    assert works.calls == [] and held["why"] == "ok" and held["adapter"] == "agentshell"
    assert "work_started" not in agent._host_rec["teams"]["h"]


async def test_a_fill_a_scheduled_start_and_a_move_make_nothing(
    agent, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_tmux_server_outside_unit import _idle_member, _pane

    s = await _idle_member(agent, tmp_path, "m")
    s.unattended, s.login = True, "agentshell:a"
    _stub(monkeypatch, gaps=LACKS_BOTH)
    replayed: list[str] = []

    async def replay(rec, why, **kw):
        replayed.append(why)

    monkeypatch.setattr(agent, "_replay", replay)
    now = datetime.now(UTC)
    await agent._move_login(s, "agentshell:b")  # the move: nothing closed, no mark
    assert s.moving is None and await _pane(agent, s.id)
    s.state, s.seat, s.seat_due = "closed", {"trigger": "asks"}, {"by": "test"}
    await agent._fill(s, now, [s])
    s.state, s.seat, s.start_at = "scheduled", None, now.isoformat().replace("+00:00", "Z")
    await agent._scheduled_start(s, now)
    assert replayed == [] and not s.restarts and s.state == "scheduled"
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


async def test_a_held_record_and_a_persons_own_session_are_never_refused(
    agent, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub(monkeypatch, gaps=LACKS_BOTH)
    async with LocalClient() as c:
        for name, extra in (("held", {"held": True, "unattended": True, "seat": {"trigger": "asks"}}), ("mine", {})):
            d = tmp_path / name
            d.mkdir()
            s = await c.call("create", name=name, dir=str(d), adapter="agentshell", **extra)
            assert agent.sessions[s["id"]].tool_lacks == ["usage", "limited"]


def test_a_metered_login_is_asked_as_any_other() -> None:
    for lacks_at, needs in (("kmaster", True), ("laptop", False)):
        read = _read(lacks_at, {})
        read["tools"][0]["logins"][0]["settings"] = {"billing": "metered"}
        assert bool(teamstore.login_rows(read, {})["gemini:g"]["needs_ok"]) is needs


def test_a_persons_start_of_a_concluded_team_is_refused_before_it_closes_anything(world):  # noqa: F811
    from test_busy_seat_start import _seated, _team

    from shiftlead import cli, teamrun
    from shiftlead import teams as teams_mod

    tmp_path, state = world
    state["host"] = {"host": "local"}
    _seated(tmp_path)
    _team(state, members="idle", seat={"state": "exited"})
    for s in state["sessions"]:
        v = state["verdicts"].get(s["name"], {"name": s["name"], "verdict": "free"})
        state["verdicts"][s["name"]] = {**v, "refused": adapters.unattended_refusal("agentshell", ["usage"])}
    with pytest.raises(teams_mod.TeamError, match="nothing closed or created: Shell cannot run unattended"):
        teamrun.start(cli.call_sync, cli._org_here(), "ao-grind", "kmaster")
    assert not [m for m, _ in state["calls"] if m in ("close", "create", "relaunch")]
    asked = [p for m, p in state["calls"] if m == "name_check"]
    assert any(p.get("unattended") and p.get("adapter") for p in asked)  # a seat written held is not asked
