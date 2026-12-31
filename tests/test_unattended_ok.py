"""Design §4.3 *Unattended work needs a usage reading and a limit* (TD-3612): a tool that lacks either runs
unattended only with the person's OK, `unattended_ok`."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from _stubs import AgentShellStub
from test_cli_teams import world  # noqa: F401  (the fixture)
from test_login_move import HANDOFF, _node_record, _stage_session, launched, rows  # noqa: F401  (the fixtures)
from test_tmux_server_outside_unit import _idle_member, _pane

from sessionorc import adapters, paths, settings, teamstore
from sessionorc.agent_common import RpcError
from sessionorc.client import AgentError, LocalClient
from shiftlead import cure, unattended

UI = Path(__file__).resolve().parent.parent / "src" / "shiftlead" / "ui"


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
        with pytest.raises(
            AgentError, match="changed since this page read it — reload: it now lacks usage and limited"
        ):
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
    found = teamstore.login_rows(_read("kmaster", {}), {})
    order = ["gemini:g", "claude-code:m"]
    assert teamstore.pick(order, "pro", found)["login"] == "claude-code:m"
    assert teamstore.pick(["gemini:g"], "pro", found)["state"] == "none"
    assert teamstore.cannot_run("t", "f", ["pro"], ["gemini:g"], found)
    assert teamstore.reasons(order, found)["gemini:g"] == "needs your OK on Tools"
    # a running session on it is neither moved nor stopped by a withdrawal
    assert teamstore.next_login(order, "gemini:g", "pro", found) is None
    # with the OK, and where only another host lacks it, the login is picked
    for read in (_read("kmaster", {"usage": "2026-12-22"}), _read("laptop", {})):
        assert teamstore.pick(order, "pro", teamstore.login_rows(read, {}))["login"] == "gemini:g"


def test_the_cure_names_the_ok() -> None:
    found = teamstore.login_rows(_read("kmaster", {}), {})
    got = cure.read(["gemini:g"], "pro", teamstore.HostLogins("kmaster", found, {"host": "kmaster"}), node=False)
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
    said_line = unattended.status_line(rec | {"needs_ok": ["usage"]})
    assert said_line.endswith("needs your OK to run unattended: `ao tools allow gemini`")
    assert unattended.status_line(rec) == ""  # a view that says nothing draws nothing


# the tick and the person's restart ask before they close (§4.3 *A restart asks before it closes*)


async def test_no_restart_is_made_until_the_ok(agent, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _idle_member(agent, tmp_path, "t")
    s.unattended = True
    _stub(monkeypatch, gaps=LACKS_BOTH)
    now = datetime.now(UTC)
    s.restart_wanted = {"at": now.isoformat().replace("+00:00", "Z"), "why": "context bound"}
    before = list(s.restarts)
    with pytest.raises(AgentError, match="cannot run unattended here"):
        async with LocalClient() as c:
            await c.call("restart", id=s.id)  # the person's Restart
    await agent._wanted_restart(s, now)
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


@pytest.mark.first_shape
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


@pytest.mark.parametrize(
    "rule",
    [  # rule 7 and the cache restart run on no record after the cut-over (§4.9e); a lost brief is still replayed
        pytest.param("changed-brief", marks=pytest.mark.first_shape),
        "lost-brief",
        pytest.param("lapsed-cache", marks=pytest.mark.first_shape),
    ],
)
async def test_each_of_the_ticks_brief_and_cache_restarts_asks_before_it_closes(
    agent, tmp_path, monkeypatch: pytest.MonkeyPatch, rule: str
) -> None:
    from sessionorc import agent_common

    s = await _idle_member(agent, tmp_path, "c")
    now = datetime.now(UTC)
    s.confidence, s.since = "hook", (now - timedelta(hours=9)).isoformat()
    s.context = {"tokens": agent_common.CACHE_FLOOR + 1}
    if rule == "changed-brief":
        s.brief_changed = True
    elif rule == "lost-brief":
        s.first_prompt_error = agent_common.FIRST_PROMPT_NO_HOOK
    run = {"changed-brief": agent._brief_restart, "lost-brief": agent._lost_brief}.get(rule, agent._cache_restart)
    closed, replayed = AsyncMock(), AsyncMock()
    monkeypatch.setattr(agent, "_close", closed)
    monkeypatch.setattr(agent, "_replay", replayed)
    _stub(monkeypatch, gaps=LACKS_BOTH)
    await run(s, now)
    assert not closed.called and not replayed.called and not s.restarts and not s.restart_ceiling
    assert s.state == "idle" and await _pane(agent, s.id)
    _ok("usage", "limited")  # the same record, the OK given: the restart is the one that was due
    await run(s, now)
    assert closed.called and replayed.called
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


async def test_a_persons_restart_of_a_session_launched_on_a_list_asks_before_it_closes(
    agent,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    launched,  # noqa: F811
    rows,  # noqa: F811
) -> None:
    """Its launch record keeps the login beside the list, so the create picks nothing and the pick tests nothing."""
    sid = await _stage_session(agent, tmp_path)
    s = agent.sessions[sid]
    s.state = "idle"
    s.git = {"branch": "w", "dirty": 0, "unpushed": 0, "upstream": "origin/w"}
    assert s.login and s.login_list
    monkeypatch.setattr(adapters.find("hookstub"), "gaps", LACKS_BOTH, raising=False)
    assert agent._team_needs_ok([s]) is s  # and a team's start waits for it too
    with pytest.raises(AgentError, match="cannot run unattended here"):
        async with LocalClient() as c:
            await c.call("restart", id=sid)
    assert agent.sessions[sid] is s and s.state == "idle" and await _pane(agent, sid) and not s.restarts
    await asyncio.to_thread(agent.tmux.kill_session, sid)


async def test_a_nodes_login_move_asks_before_it_closes(agent, monkeypatch: pytest.MonkeyPatch) -> None:
    from conftest import park_ticks

    await park_ticks(agent)
    s = _node_record(agent, tool_lacks=["usage"])
    routed = AsyncMock()
    monkeypatch.setattr(agent, "_route_act", routed)
    got = await agent._take_login_move("laptop", {"id": s.id, "to": "hookstub:second", "handoff": HANDOFF})
    assert got["moved"] is False and "cannot run unattended here" in got["why"]
    routed.assert_not_called()
    assert s.state == "limited" and not s.restarts and not s.closed_for


async def test_a_node_with_no_report_of_a_tool_is_judged_by_the_homes_adapter(
    agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    from conftest import park_ticks

    await park_ticks(agent)
    s = _node_record(agent)
    _stub(monkeypatch, gaps=LACKS_BOTH)
    assert agent._ok_missing(s, "agentshell") == ["usage", "limited"]
    agent._node_tools["laptop"] = {
        "read": {"tools": [{"adapter": "agentshell", "unattended": {"lacks": {"usage": [], "limited": []}}}]}
    }
    assert agent._ok_missing(s, "agentshell") == []


async def test_a_node_refuses_without_the_ok_and_takes_the_next_create_after_it(
    agent, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A node reads the OK in its replica of the home's `settings.yml`."""
    from conftest import park_ticks

    await park_ticks(agent)
    _stub(monkeypatch, gaps=LACKS_BOTH)
    monkeypatch.setattr(agent, "mode", "node")
    monkeypatch.setattr(agent, "_switched_before_home", lambda: False)
    d = tmp_path / "n"
    d.mkdir()
    async with LocalClient() as c:
        for extra in ({}, {"resume": "abc"}, {"start_at": "2099-01-01T00:00:00Z"}):
            with pytest.raises(AgentError, match="cannot run unattended here"):
                await c.call("create", name="u", dir=str(d), adapter="agentshell", unattended=True, **extra)
        mine = await c.call("create", name="i", dir=str(d), adapter="agentshell")
        # a node's `set_mode` is the home's, sent on to it over the link: the node's own method is what answers there
        with pytest.raises(RpcError, match="cannot run unattended here"):
            await agent.rpc_set_mode(id=mine["id"], unattended=True)
        _ok("usage", "limited")
        assert (await agent.rpc_set_mode(id=mine["id"], unattended=True))["unattended"]
        d2 = tmp_path / "n2"
        d2.mkdir()
        later = await c.call(
            "create",
            name="u",
            dir=str(d2),
            adapter="agentshell",
            unattended=True,
            start_at="2099-01-01T00:00:00Z",
        )
    s = agent.sessions[later["id"]]
    replayed = AsyncMock()
    monkeypatch.setattr(agent, "_replay", replayed)
    now = datetime.now(UTC)
    s.start_at = now.isoformat()
    _ok()  # withdrawn after it was scheduled: its start is not made
    await agent._scheduled_start(s, now)
    assert not replayed.called and s.state == "scheduled"
    _ok("usage", "limited")
    await agent._scheduled_start(s, now)
    assert replayed.called
    await asyncio.to_thread(agent.tmux.kill_session, mine["id"])


async def test_ao_tools_allow_and_disallow(agent, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    from shiftlead import cli

    _stub(monkeypatch, gaps=LACKS_BOTH)

    async def ao(*argv: str) -> tuple[int, str]:
        code = await asyncio.to_thread(cli.main, ["tools", *argv])
        got = capsys.readouterr()
        return code, got.out + got.err

    for verb, said in (("allow", "no host here has an adapter for 'gemni'"), ("disallow", "nothing was withdrawn")):
        code, out = await ao(verb, "gemni")
        assert code == 1 and said in out
        code, out = await ao(verb, "gemni", "--json")
        assert code == 1 and "error" in json.loads(out)
    assert settings.unattended_ok(settings.load()) == {}
    code, out = await ao("allow", "claude-code")
    assert code == 1 and "lacks nothing" in out
    code, out = await ao("allow", "agentshell")
    assert code == 0 and "may now run unattended" in out and "Missing: usage and limited" in out
    assert set(settings.unattended_ok(settings.load())["agentshell"]) == {"usage", "limited"}
    code, out = await ao("disallow", "agentshell")
    assert code == 0 and "no longer runs unattended" in out
    assert settings.unattended_ok(settings.load()) == {}
    code, out = await ao("disallow", "agentshell")
    assert code == 1 and "nothing was withdrawn" in out


@pytest.mark.parametrize("why", ["crash", "lost-brief"])
async def test_a_nodes_replay_on_a_list_is_tested_by_the_pick(agent, monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    """The home's launch record holds the list and no login, while the record holds the login the node picked."""
    from conftest import park_ticks

    await park_ticks(agent)
    s = _node_record(agent, tool_lacks=["usage"])
    monkeypatch.setitem(agent._link_muxes, "laptop", object())
    routed = AsyncMock(return_value={"id": "ao-build@laptop"})
    monkeypatch.setattr(agent, "_route_act", routed)
    assert s.login and not await agent._start_refused(s)
    assert agent._team_needs_ok([s]) is None
    await agent._replay(s, why, keep_mail=True)
    method, params = routed.call_args.args[:2]
    assert method == "create" and params["login_list"] and not params.get("login")
    # a move names its login, so no pick follows and it is asked
    assert await agent._start_refused(s, "hookstub", {"login": "hookstub:second"})


async def test_a_nodes_replay_on_a_named_login_waits_for_the_ok(agent, monkeypatch: pytest.MonkeyPatch) -> None:
    from conftest import park_ticks

    await park_ticks(agent)
    s = _node_record(agent, tool_lacks=["usage"])
    path = paths.launch_dir() / "ao-build@laptop.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"login": s.login}))
    routed = AsyncMock()
    monkeypatch.setattr(agent, "_route_act", routed)
    assert await agent._start_refused(s)
    assert agent._team_needs_ok([s]) is s
    await agent._replay(s, "crash", keep_mail=True)
    routed.assert_not_called()


async def test_the_tick_writes_what_the_tool_lacks(agent, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A record made before the field existed gains it."""
    s = await _idle_member(agent, tmp_path, "w")
    assert s.tool_lacks == []
    _stub(monkeypatch, gaps=LACKS_BOTH)
    await agent.tick()
    assert s.tool_lacks == ["usage", "limited"]
    assert agent.store.load(s.id).tool_lacks == ["usage", "limited"]
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


async def test_ao_status_from_a_session_says_the_ok_only_while_it_is_needed(
    agent, tmp_path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shiftlead import cli

    s = await _idle_member(agent, tmp_path, "s")
    s.tool_lacks = ["usage", "limited"]
    _stub(monkeypatch, gaps=LACKS_BOTH)
    said = "Shell needs your OK to run unattended: `ao tools allow agentshell`"

    async def status(session: str) -> str:
        monkeypatch.setenv("SHIFTLEAD_SESSION", session)
        assert await asyncio.to_thread(cli.main, ["status"]) == 0
        return capsys.readouterr().out

    for who in (s.id, ""):
        _ok()
        assert said in await status(who)
        _ok("usage", "limited")
        assert "needs your OK" not in await status(who)
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


# -- the pages (TD-3613) --------------------------------------------------------------------------------------------

_USAGE_WORDS = "Not run unattended: ShiftLead cannot read its usage, so nothing pauses it before its limit"


@pytest.mark.parametrize(
    "lacks, ok, words, wanted",
    [
        (["usage"], [], _USAGE_WORDS, True),
        (
            ["usage", "limited"],
            [],
            "Not run unattended: ShiftLead cannot read its usage or tell when it has met its limit, so nothing pauses "
            "it and a session that has run out looks idle",
            True,
        ),
        (
            ["usage", "limited"],
            ["usage"],  # the limit alone, the usage allowed earlier
            "Not run unattended: ShiftLead cannot tell when it has met its limit, so a session that has run out looks "
            "idle",
            True,
        ),
        (["usage"], ["usage"], "Runs unattended without a usage reading · you allowed it 22 Dec", False),
        (
            ["usage", "limited"],
            ["usage", "limited"],
            "Runs unattended without a usage reading or a limit ShiftLead can read · you allowed it 22 Dec",
            False,
        ),
    ],
)
def test_the_pages_line_in_each_case(lacks: list[str], ok: list[str], words: str, wanted: bool) -> None:
    said = {
        "lacks": {k: ["kmaster"] if k in lacks else [] for k in ("usage", "limited")},
        "ok": dict.fromkeys(ok, "2026-12-22"),
    }
    got = unattended.page_line(said, "kmaster")
    assert got == {"text": words, "wanted": wanted, "lacks": lacks, "hover": ""}  # Allow sends all it lacks


def test_no_line_for_a_tool_that_lacks_nothing_and_a_nodes_lack_names_the_node() -> None:
    assert unattended.page_line({"lacks": {"usage": [], "limited": []}, "ok": {}}, "kmaster") is None
    assert unattended.page_line(None, "kmaster") is None
    got = unattended.page_line({"lacks": {"usage": ["laptop"], "limited": []}, "ok": {}}, "kmaster")
    assert got and got["wanted"] and got["text"].startswith("Not run unattended on laptop: ")
    assert got["hover"] == "updating ShiftLead on laptop may end the need"


def _tools_read(host: str, lacks: list[str], ok: dict | None = None, at: str = "kmaster") -> dict:
    said = {"lacks": {k: [at] if k in lacks else [] for k in ("usage", "limited")}, "ok": ok or {}}
    card = {"adapter": "gemini", "label": "Gemini", "installed": True, "supported": True, "version": "1.0",
            "binary": "/bin/gemini", "found": [], "accounts": [], "logins": [], "unattended": said}  # fmt: skip
    return {"host": host, "switched": False, "tools": [card], "not_ready": []}


@pytest.mark.parametrize("node_only", [False, True])
def test_the_tools_page_draws_one_line_for_a_tool_on_the_home_and_a_node(monkeypatch, node_only: bool) -> None:
    from fastapi.testclient import TestClient

    from sessionorc import hosts
    from shiftlead.ui import app as app_mod

    at = "laptop" if node_only else "kmaster"
    far = {**_tools_read("laptop", ["usage"], at=at), "link": {"up": True}, "passed_at": "2026-12-24T00:00:00Z"}
    far["switched"] = True
    calls = []

    async def call(method, **params):
        calls.append((method, params))
        if method == "tools":
            return far if params.get("host") else _tools_read("kmaster", ["usage"], at=at)
        if method == "set_settings":
            raise app_mod.HTTPException(409, "Gemini changed since this page read it — reload")
        return {}

    monkeypatch.setattr(app_mod, "agent_call", call)
    monkeypatch.setattr(hosts, "nodes", lambda: {"laptop": {}})
    monkeypatch.setattr(hosts, "is_node", lambda: False)
    with TestClient(app_mod.create_app()) as c:
        text = c.get("/tools").text
        assert text.count('class="toolok wanted"') == 1 and text.count('id="unattended-gemini"') == 1
        assert text.index('id="unattended-gemini"') < text.index('data-node="laptop"')  # the home's part first
        assert ("on laptop: ShiftLead cannot read its usage" in text) is node_only
        assert 'data-lacks="usage"' in text and ">Allow</button>" in text
        r = c.post("/api/tools/unattended", json={"tool": "gemini", "lacks": ["usage"]})
    assert ("set_settings", {"unattended_ok": {"tool": "gemini", "lacks": ["usage"]}}) in calls
    assert r.status_code == 409 and "changed since this page read it" in r.json()["detail"]


def test_the_needs_your_ok_line_is_on_a_running_or_exited_unattended_record_alone(monkeypatch) -> None:

    from shiftlead.ui import cards

    rec = {"id": "ao-x-y", "name": "y", "adapter": "gemini", "host": "kmaster", "unattended": True}
    words = "Gemini needs your OK to run unattended"
    for state in ("working", "exited"):
        got = cards.view({**rec, "state": state, "needs_ok": ["usage"]})
        assert got["ok_line"]["text"] == words and "until you press Allow on Tools" in got["ok_line"]["full"]
    # an interactive, a closed or an allowed record's view carries no `needs_ok` (the host agent's `_view`)
    assert cards.view({**rec, "state": "working"})["ok_line"] is None
    gone = cards.view({**rec, "state": "exited", "needs_ok": ["usage"], "adapter_missing": True})
    assert gone["adapter_missing"] and gone["ok_line"] is None


async def test_the_view_says_it_only_where_wanted(agent, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _idle_member(agent, tmp_path, "t")
    s.tool_lacks, s.unattended = ["usage"], True
    for state in ("idle", "exited"):
        s.state = state
        assert agent._view(s)["needs_ok"] == ["usage"]
    s.state = "closed"
    assert "needs_ok" not in agent._view(s)
    s.state, s.unattended = "idle", False
    assert "needs_ok" not in agent._view(s)
    s.unattended = True
    _ok("usage")
    assert "needs_ok" not in agent._view(s)


def test_the_cure_links_to_the_tools_line_and_the_inbox_rows_have_words() -> None:
    from datetime import UTC, datetime

    from shiftlead.ui import inbox
    from shiftlead.ui.common import templates

    cure_t = templates.get_template("cure.html").module
    found = teamstore.login_rows(_read("kmaster", {}), {})
    got = cure.read(["gemini:g"], "pro", teamstore.HostLogins("kmaster", found, {"host": "kmaster"}), node=False)
    assert 'href="/tools#unattended-gemini"' in str(cure_t.cure(got, "#teamadd"))
    held = {"why": "ok", "adapter": "gemini", "host": "kmaster"}
    assert inbox.work_held(held, datetime.now(UTC)) == "Gemini needs your OK on Tools"
    said = inbox._stuck_team_words({"team": "night", "held": held}, datetime.now(UTC))
    assert said == "night waits for your OK for Gemini on Tools"


_NEEDS = {"adapter": "gemini", "host": "kmaster", "unattended": True, "needs_ok": ["usage"]}


def _record(where: Path) -> dict:
    at = "2026-12-24T00:00:00+00:00"
    return {"id": "ao-x-y", "name": "y", "kind": "agent", "dir": str(where), "state": "idle", "confidence": "hook",
            "since": at, "created": at, "pane": True, "tail": []}  # fmt: skip


@pytest.mark.parametrize("compact", [False, True])
def test_the_card_draws_the_needs_your_ok_line(tmp_path, monkeypatch: pytest.MonkeyPatch, compact: bool) -> None:
    from shiftlead.ui.app import templates, view

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    base = _record(tmp_path)
    card = templates.get_template("card.html")
    got = card.render(s={**view({**base, **_NEEDS}), "compact": compact})
    line = re.search(r'<div class="meta routed no-adapter needs-ok" title="([^"]*)">([^<]*)</div>', got)
    assert line and line[2] == "Gemini needs your OK to run unattended" and "Allow on Tools" in line[1]
    assert "needs-ok" not in card.render(s={**view({**base, **_NEEDS, "needs_ok": []}), "compact": compact})


def test_the_focus_header_draws_the_mark_and_hides_it_without(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from shiftlead.ui.app import templates, view

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path))
    base = _record(tmp_path)

    def mark(rec: dict) -> tuple[str, str]:
        s = {**view(rec), "grants_all": [], "ready": []}
        html = templates.get_template("focus.html").render(s=s, host="h", active="Sessions", popped=False)
        got = re.search(r'<span class="([^"]*)" id="fneedsok"\s+title="[^"]*">([^<]*)</span>', html)
        assert got
        return got[1], got[2]

    assert mark({**base, **_NEEDS}) == ("badge brief", "Gemini needs your OK to run unattended")
    assert mark({**base, **_NEEDS, "needs_ok": []}) == ("badge brief hidden", "")


def test_a_phones_sheet_and_dot_carry_every_mark_of_the_identity_line() -> None:
    """A phone hides the header: a mark left out of `SHEET_MARKS` is one it never shows (§4.5a *the sheet*)."""
    html = (UI / "templates" / "focus.html").read_text()
    head = html[html.index('id="fhead"') : html.index('id="facts"')]
    marks = set(re.findall(r'<(?:span|button) class="badge[^>]*?\sid="(f\w+)"', head, re.S))
    js = (UI / "static" / "app.js").read_text()
    listed = js[js.index("const SHEET_MARKS = [") :]
    listed = set(re.findall(r'"#(\w+)"', listed[: listed.index("];")]))
    assert {"fneedsok", "fnoadapter"} <= marks
    assert marks - listed == {"ftermmark"}  # the terminal's own mark, filed as its own entry


def test_a_refused_allow_is_said_under_the_tools_line(tmp_path) -> None:
    """§4.5a **Allow**: the host agent's words, in place. The line holds an alert of its own, and the press writes
    the refusal into it and is enabled again; run in node, since the rule is JavaScript."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    said = {"text": "Not run unattended", "wanted": True, "lacks": ["usage"], "hover": ""}
    from shiftlead.ui.common import templates

    card = {"adapter": "gemini", "label": "Gemini", "found": [], "accounts": [], "logins": [], "ok_line": said}
    part = {"host": "kmaster", "switched": False, "not_ready": [], "tools": [card]}
    html = templates.get_template("tools.html").render(t=part, nodes=[], agent_down=False, active="Tools", host="h")
    row = html[html.index('<div class="toolok wanted"') :]
    row = row[: row.index("</div></div>") + len("</div></div>")]
    assert row.index('class="note tooloktext"') < row.index("toolokpress") < row.index("toolokwhy")
    assert 'id="unattended-gemini"' in row and 'role="alert" hidden' in row
    assert html.index('class="toolhead"') < html.index('id="unattended-gemini"')
    probe = tmp_path / "allow_probe.js"
    probe.write_text("""
const fs = require("fs"); const noop = () => {};
const el = () => ({ dataset: {}, style: {}, addEventListener: noop, appendChild: noop,
  classList: { toggle: noop, add: noop, remove: noop, contains: () => false },
  querySelector: () => null, querySelectorAll: () => [], contains: () => false });
const why = { hidden: true, textContent: "" };
const row = { dataset: { tool: "gemini" }, querySelector: (s) => (s === ".toolokwhy" ? why : null) };
let press; const sent = [];
const button = { ...el(), dataset: { lacks: "usage" }, disabled: false, closest: (s) => (s === ".toolok" ? row : null),
  addEventListener: (_, f) => { press = f; } };
const page = { ...el(), querySelectorAll: (s) => (s === ".toolokpress" ? [button] : []) };
global.window = {}; global.document = { documentElement: el(), body: el(),
  querySelector: (s) => (s === "#toolspage" ? page : null), querySelectorAll: () => [], addEventListener: noop,
  createElement: () => el(), getElementById: () => null };
global.localStorage = { getItem: () => null, setItem: noop }; global.matchMedia = () => ({ matches: false });
global.setInterval = noop; global.location = { pathname: "/tools", protocol: "http:", host: "x", search: "" };
global.fetch = (url, init) => { sent.push([url, init.body]); return Promise.resolve(
  { ok: false, statusText: "Conflict", json: () => Promise.resolve({ detail: "Gemini changed: reload" }) }); };
eval(fs.readFileSync(process.argv[2], "utf8"));
window.AO.tools();
press().then(() => {
  console.log(JSON.stringify([why.textContent, why.hidden, button.disabled, sent])); process.exit(0);
});
""")
    run = subprocess.run([node, str(probe), str(UI / "static" / "app.js")], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    text, hidden, disabled, sent = json.loads(run.stdout)
    assert (text, hidden, disabled) == ("Gemini changed: reload", False, False)
    assert sent == [["/api/tools/unattended", '{"tool":"gemini","lacks":["usage"]}']]
