"""TD-2514: where the home's tmux unit is installed, the host agent starts no tmux server outside it (design §4.1).

On 2026-11-29 a server outside the unit held the default socket: `shiftlead-tmux.service` restarted ~48 times in
two minutes, and the sessions ran outside its memory limit. `ensure_server` ran `start-server`, so it could make
such a server itself. These tests run the agent on a private socket with the unit file pointed at a temp path.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from datetime import UTC, datetime, timedelta

import pytest
from conftest import kill_private_server, private_socket_name
from test_cli_teams import world  # noqa: F401 — `world` is a fixture

from sessionorc import identity
from sessionorc.client import AgentError, LocalClient
from sessionorc.tmux import Tmux, TmuxError

UNIT_CGROUP = "/system.slice/shiftlead-tmux.service"


@pytest.fixture
def unit(agent, tmp_path):
    f = tmp_path / "shiftlead-tmux.service"
    f.write_text("[Service]\n")
    agent.tmux_unit_file = f
    return f


async def _create(name, tmp_path):
    async with LocalClient() as person:
        return await person.call("create", name=name, dir=str(tmp_path), adapter="agentshell", argv=["bash", "--norc"])


async def test_with_the_unit_installed_and_down_a_create_fails_and_starts_no_server(agent, unit, tmp_path):
    await asyncio.to_thread(agent.tmux.kill_server)
    assert await asyncio.to_thread(agent.tmux.server_pid) is None
    with pytest.raises(Exception, match="shiftlead-tmux.service is installed and not running"):
        await _create("down", tmp_path)
    assert await asyncio.to_thread(agent.tmux.server_pid) is None, "a create made a server outside the unit"
    assert not [s for s in agent.sessions.values() if s.name == "down"]


async def test_with_the_unit_installed_a_stray_server_is_named_and_no_session_made_in_it(agent, unit, tmp_path):
    pid = await asyncio.to_thread(agent.tmux.server_pid)  # this test's server: a stray to the unit
    cgroup = agent.proc.cgroup(pid)
    assert identity.server_placement(cgroup) != "system"
    with pytest.raises(Exception, match=rf"outside its unit holds the default socket: pid {pid}, cgroup "):
        await _create("stray", tmp_path)
    assert not [p for p in await asyncio.to_thread(agent.tmux.list_panes) if "stray" in p.session]
    got = (await agent.rpc_doctor())["tmux"]
    assert got["unit"] is True and got["pid"] == pid and got["runs"] != "system"


async def test_the_units_own_server_takes_a_create(agent, unit, tmp_path, monkeypatch):
    read = agent.proc.cgroup
    server = await asyncio.to_thread(agent.tmux.server_pid)
    monkeypatch.setattr(agent.proc, "cgroup", lambda pid: UNIT_CGROUP if pid == server else read(pid))
    got = await _create("unitok", tmp_path)
    assert got["id"] in agent.sessions
    await asyncio.to_thread(agent.tmux.kill_session, got["id"])


async def test_without_the_unit_a_create_starts_the_server(agent, tmp_path):
    agent.tmux_unit_file = tmp_path / "absent.service"
    await asyncio.to_thread(agent.tmux.kill_server)
    got = await _create("nounit", tmp_path)
    assert await asyncio.to_thread(agent.tmux.server_pid)  # a dev run, a scratch home, a node: as before
    await asyncio.to_thread(agent.tmux.kill_session, got["id"])


def test_a_named_socket_is_never_the_units():
    from sessionorc.agent import HostAgent
    from sessionorc.tmux import Tmux

    assert HostAgent(tmux=Tmux(socket_name="x")).tmux_unit_file is None
    assert str(HostAgent(tmux=Tmux()).tmux_unit_file) == identity.TMUX_UNIT_FILE


def test_the_refusal_names_the_unit_or_the_stray():
    assert identity.server_refusal(42, UNIT_CGROUP) is None
    assert "sudo systemctl start shiftlead-tmux.service" in identity.server_refusal(None, None)
    why = identity.server_refusal(42, "/user.slice/user-1000.slice/session-4.scope")
    assert "pid 42" in why and "session-4.scope" in why
    assert "cgroup unreadable" in identity.server_refusal(42, None)


# The review of #5239: the refusal is asked before anything is touched (design §4.1).


def _git(cwd, *args) -> str:
    import subprocess

    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


async def test_a_refused_create_makes_no_worktree_and_reads_as_a_plain_refusal(agent, unit, tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "one")
    await asyncio.to_thread(agent.tmux.kill_server)
    async with LocalClient() as person:
        with pytest.raises(AgentError) as got:
            await person.call("create", name="wt", dir=str(repo), worktree="wt1", adapter="agentshell", argv=["bash"])
    assert str(got.value).startswith("the tmux server's unit"), "the reply is the refusal, not an exception's name"
    assert not (repo / ".claude" / "worktrees" / "wt1").exists(), "a refused create left a worktree"
    assert "wt1" not in _git(repo, "branch", "--list", "wt1")


async def _idle_member(agent, tmp_path, name):
    from conftest import park_ticks

    await park_ticks(agent)
    (tmp_path / name).mkdir()
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create",
                name=name,
                dir=str(tmp_path / name),
                adapter="agentshell",
                argv=["bash", "--norc"],
                unattended=True,
                supervised=True,
            )
        )["id"]
    s = agent.sessions[sid]
    s.state = "idle"
    s.git = {"branch": "w", "dirty": 0, "unpushed": 0, "upstream": "origin/w"}
    return s


async def _pane(agent, sid) -> bool:
    return any(p.session == sid for p in await asyncio.to_thread(agent.tmux.list_panes))


async def test_a_persons_restart_under_a_stray_leaves_the_session_running(agent, tmp_path, monkeypatch):
    s = await _idle_member(agent, tmp_path, "r")  # started before the unit is installed: it runs in the stray
    f = tmp_path / "shiftlead-tmux.service"
    f.write_text("[Service]\n")
    agent.tmux_unit_file = f
    monkeypatch.setattr(agent, "_restart_check", lambda s, now: agent._read_launch(agent._address(s)))
    async with LocalClient() as person:
        with pytest.raises(AgentError, match=r"the restart of r was not made: a tmux server outside its unit"):
            await person.call("restart", id=s.id)
    assert agent.sessions[s.id] is s and s.state == "idle" and await _pane(agent, s.id), "the restart closed it"
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


async def test_the_ticks_restart_under_a_stray_closes_nothing_and_counts_nothing(agent, tmp_path):
    s = await _idle_member(agent, tmp_path, "t")
    f = tmp_path / "shiftlead-tmux.service"
    f.write_text("[Service]\n")
    agent.tmux_unit_file = f
    now = datetime.now(UTC)
    s.restart_wanted = {"at": now.isoformat().replace("+00:00", "Z"), "why": "context bound"}
    before = list(s.restarts)
    await agent._wanted_restart(s, now)
    assert s.state == "idle" and await _pane(agent, s.id) and s.restarts == before and not s.restart_ceiling
    await agent._replay(s, "crash", keep_mail=True)  # every replay: no attempt, no entry toward the ceiling
    assert s.restarts == before and agent.sessions[s.id] is s
    agent.tmux_unit_file = None  # the unit gone: the same restart is taken
    await agent._wanted_restart(s, now)
    assert agent.sessions[s.id] is not s and [r["why"] for r in agent.sessions[s.id].restarts] == ["wanted"]
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


# The second review of #5239: a team's start (a schedule's at a reset, rule 8's) asks the refusal before it writes
# anything, and the tick says the refusal once rather than a line that a restart is made (design §4.1, §6).

REFUSED = "the tmux server's unit shiftlead-tmux.service is installed and not running"


def _refusing(agent, monkeypatch, why: list[str | None]):
    """The server's refusal stood in for, by the list's one item: a string refuses, None lets the start go."""
    monkeypatch.setattr(agent, "_server_refusal", lambda: why[0])


@pytest.mark.first_shape
async def test_a_schedules_reset_under_a_refusal_waits_and_fires_once_the_unit_runs(agent, monkeypatch):
    import test_schedule as ts

    from sessionorc.agent_common import SCHEDULE_LATE

    replays = await ts._setup(agent, monkeypatch, ts._rec("grinder-ao-1"))
    why: list[str | None] = [REFUSED]
    _refusing(agent, monkeypatch, why)
    now = datetime.now(UTC)
    past = now - timedelta(minutes=2)
    ts._reading(agent, past + timedelta(days=7))
    agent._host_rec.setdefault("teams", {})["g"] = {
        "schedule_next": {"profile": "grind", "window": "week", "at": ts._iso(past)},
        "work_waiting": {"at": "x", "members": {}},
    }
    await agent._schedules(now)
    rec = ts._rec_of(agent)
    assert replays.calls == [] and "schedule_fired" not in rec, "a refused start is no start"
    assert rec["schedule_next"]["at"] == ts._iso(past) and rec["schedule_next"]["held"] == "tmux"
    # the wait's why reaches both surfaces in its own words, never a node's link (§6 *Schedule*, §4.5a starts note)
    starts = agent._schedule_starts("g", {"start": "reset", "profile": "grind", "window": "week"}, now)
    assert starts == {"at": ts._iso(past), "held": "tmux"}
    from shiftlead import cli
    from shiftlead.ui import uiconf

    rule = {"start": "reset", "profile": "grind", "window": "week"}
    assert cli._schedule_words({"schedule": rule, "starts": starts}).endswith(" (held for the tmux server's unit)")
    monkeypatch.setattr(uiconf, "_read", {"person": {}, "migrate": [], "teams": {}})
    uiconf.set_read({"teams": {"g": {"schedule": rule, "starts": starts}}})
    assert uiconf.team_starts("g").endswith(" · held for the tmux server's unit")
    rec["schedule_next"]["held"] = True  # a record written before the why: a link, as it was
    assert agent._schedule_starts("g", rule, now)["held"] == "link"
    rec["schedule_next"]["held"] = "tmux"
    assert "work_waiting" in rec, "rule 8's mark stays while nothing started"
    await agent._schedules(now + SCHEDULE_LATE + timedelta(minutes=5))
    assert replays.calls == [] and "schedule_fired" not in ts._rec_of(agent), "a held reset is never counted late"
    why[0] = None  # the unit's server answers: the same reset fires
    await agent._schedules(now + SCHEDULE_LATE + timedelta(minutes=6))
    assert [c[0] for c in replays.calls] == ["grinder-ao-1"] and ts._rec_of(agent)["schedule_fired"] == ts._iso(past)


@pytest.mark.first_shape
async def test_rule_8s_start_under_a_refusal_is_held_and_counts_no_start(agent, tmp_path, monkeypatch):
    import test_work_start as tw
    from conftest import park_ticks

    from sessionorc import settings as settings_mod

    await park_ticks(agent)
    settings_mod.save({"teams": {"g": {"on_work": "start"}}})
    replays = tw._Replays()
    monkeypatch.setattr(agent, "_replay", replays)
    why: list[str | None] = [REFUSED]
    _refusing(agent, monkeypatch, why)
    later = await tw._settled(agent, tmp_path, tw._rec("grinder-ao-1"))
    for _ in range(4):  # an hour of ticks with the unit down: more than WORK_STARTS_DAY, each spaced past WORK_EARLY
        await agent._work_marks(later)
        later += timedelta(minutes=31)
    rec = tw._team_rec(agent)
    assert replays.calls == [] and rec["work_waiting"]["held"] == {"why": "tmux"}
    assert "work_started" not in rec, "a start the server refused is counted toward no daily cap"
    why[0] = None
    await agent._work_marks(later)
    assert [c[0] for c in replays.calls] == ["grinder-ao-1"] and len(tw._team_rec(agent)["work_started"]) == 1


def test_the_tmux_hold_has_words_on_the_start_row_and_the_stuck_row():
    from shiftlead.ui import inbox

    assert inbox._stuck_team_words({"team": "g", "held": {"why": "tmux"}}, datetime.now(UTC)) == (
        "g waits for the tmux server's unit to run"
    )
    assert inbox.work_held({"why": "tmux"}, datetime.now(UTC)) == "the tmux server's unit is not running"


async def test_the_tick_says_the_refusal_once_and_no_restart_line(agent, tmp_path, monkeypatch, caplog):
    import logging

    s = await _idle_member(agent, tmp_path, "c")
    s.state = "exited"
    monkeypatch.setattr(agent, "_crashed", lambda s, now: True)
    why: list[str | None] = [REFUSED]
    _refusing(agent, monkeypatch, why)
    before = list(s.restarts)
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            await agent._crash_restart(s, datetime.now(UTC))
    said = [r.getMessage() for r in caplog.records]
    assert not [m for m in said if "restarting it" in m], "no line says a restart is made"
    assert len([m for m in said if REFUSED in m]) == 1, "the refusal is said once while it lasts"
    assert s.restarts == before and agent.sessions[s.id] is s
    why[0] = None
    caplog.clear()
    with caplog.at_level(logging.INFO):
        await agent._tick_refusal()
    assert any("the server is the unit's again" in r.getMessage() for r in caplog.records)
    await asyncio.to_thread(agent.tmux.kill_session, s.id)


async def test_a_refused_home_server_holds_no_restart_on_another_host(agent, tmp_path, monkeypatch):
    """TD-2847: the test before a restart is about a member of this host (design §4.1): with the home's server refused,
    a member on a node whose link is up is restarted as ever, and the home's own member beside it waits."""
    node = await _idle_member(agent, tmp_path, "n")
    home = await _idle_member(agent, tmp_path, "h")
    for s in (node, home):
        s.state = "exited"
    node.host = "node1"
    monkeypatch.setitem(agent._link_muxes, "node1", object())  # its link is up
    monkeypatch.setattr(agent, "_crashed", lambda s, now: True)
    replayed: list[str] = []

    async def replay(s, why, **kw):
        replayed.append(s.id)

    monkeypatch.setattr(agent, "_replay", replay)
    _refusing(agent, monkeypatch, [REFUSED])
    assert await agent._start_refused(home) and not await agent._start_refused(node)
    for s in (home, node):
        await agent._crash_restart(s, datetime.now(UTC))
    assert replayed == [node.id], "the home's refusal held a node's restart, or let the home's own through"
    for s in (node, home):
        await asyncio.to_thread(agent.tmux.kill_session, s.id)


def test_a_persons_start_of_a_concluded_team_is_refused_before_it_closes_anything(world):  # noqa: F811
    """Design §4.1 (TD-2514, review finding 3): a person's Start of a concluded team asks the refusal with the
    names (`name_check`'s `refused`), so it is refused before the concluded sessions are closed, never after."""
    from test_busy_seat_start import _seated, _team

    from shiftlead import cli, teamrun
    from shiftlead import teams as teams_mod

    tmp_path, state = world
    state["host"] = {"host": "local"}
    _seated(tmp_path)
    _team(state, members="idle", seat={"state": "exited"})
    for s in state["sessions"]:
        v = state["verdicts"].get(s["name"], {"name": s["name"], "verdict": "free"})
        state["verdicts"][s["name"]] = {**v, "refused": REFUSED}
    with pytest.raises(teams_mod.TeamError, match="was not started — nothing closed or created: the tmux server's"):
        teamrun.start(cli.call_sync, cli._org_here(), "ao-grind", "kmaster")
    assert not [m for m, _ in state["calls"] if m in ("close", "create", "relaunch")]
    assert {s["state"] for s in state["sessions"] if s["name"] != "techlead-ao"} >= {"idle"}


async def test_name_check_carries_the_refusal(agent, unit, tmp_path):
    got = await agent.rpc_name_check(dir=str(tmp_path), name="n")
    assert "outside its unit holds the default socket" in got["refused"] and got["verdict"] == "free"
    agent.tmux_unit_file = tmp_path / "absent.service"
    assert "refused" not in await agent.rpc_name_check(dir=str(tmp_path), name="n")


async def test_a_server_gone_between_the_check_and_the_create_is_not_made_again(agent, unit, tmp_path, monkeypatch):
    """Review finding 4: `new-session` runs under `tmux -N` where the unit is installed, so a unit's server that
    ends between `_ensure_server` and the create makes no server outside it; the create is refused in the
    refusal's words."""
    read = agent.proc.cgroup
    server = await asyncio.to_thread(agent.tmux.server_pid)
    monkeypatch.setattr(agent.proc, "cgroup", lambda pid: UNIT_CGROUP if pid == server else read(pid))
    ensure = agent._ensure_server

    def then_gone() -> bool:
        got = ensure()  # the unit's server answers the check…
        agent.tmux.kill_server()  # …and is gone before the create
        return got

    monkeypatch.setattr(agent, "_ensure_server", then_gone)
    with pytest.raises(Exception, match="shiftlead-tmux.service is installed and not running"):
        await _create("raced", tmp_path)
    assert await asyncio.to_thread(agent.tmux.server_pid) is None, "the create started a server outside the unit"


@pytest.mark.parametrize(
    "words",
    ["no server running on /tmp/x", "error connecting to /tmp/x", "server exited unexpectedly", "lost server"],
)
async def test_a_server_gone_mid_create_is_refused_the_same_whatever_tmux_prints(
    agent, unit, tmp_path, monkeypatch, words
):
    """TD-3072: under load the `-N` create that meets a server ending under it is worded *server exited
    unexpectedly*, *lost server* or *error connecting* as well as *no server running*; each is the same refusal, in its
    words, never a bare tmux error. The create's client is made to print each, deterministically, once the server is
    gone."""
    import subprocess

    read = agent.proc.cgroup
    server = await asyncio.to_thread(agent.tmux.server_pid)
    monkeypatch.setattr(agent.proc, "cgroup", lambda pid: UNIT_CGROUP if pid == server else read(pid))
    run = agent.tmux.run

    def gone_mid_create(*args, **kw):
        if "new-session" in args:
            agent.tmux.kill_server()
            return subprocess.CompletedProcess(args, 1, "", f"{words}\n")
        return run(*args, **kw)

    monkeypatch.setattr(agent.tmux, "run", gone_mid_create)
    with pytest.raises(AgentError, match="shiftlead-tmux.service is installed and not running"):
        await _create("gone", tmp_path)
    monkeypatch.setattr(agent.tmux, "run", run)
    assert await asyncio.to_thread(agent.tmux.server_pid) is None


def test_ensure_server_with_start_off_and_no_server_fails_and_starts_none():
    """TD-2842: with `start` off `ensure_server` only sets the options of a server that runs; against none it fails
    and makes none. A copy that runs `start-server` whatever `start` says fails here."""
    t = Tmux(socket_name=private_socket_name())
    try:
        assert t.server_pid() is None
        with pytest.raises(TmuxError):
            t.ensure_server(start=False)
        assert t.server_pid() is None, "ensure_server(start=False) started a server"
    finally:
        kill_private_server(t)


async def test_a_unit_server_gone_after_the_check_and_before_ensure_server_is_not_made_again(
    agent, unit, tmp_path, monkeypatch
):
    """TD-2842: the window between `_server_refusal` and `ensure_server(start=False)` inside `_ensure_server`. The
    unit's server answers the check and is gone before the options are set: the create fails, and no server runs
    outside the unit afterwards."""
    read = agent.proc.cgroup
    server = await asyncio.to_thread(agent.tmux.server_pid)
    monkeypatch.setattr(agent.proc, "cgroup", lambda pid: UNIT_CGROUP if pid == server else read(pid))
    refusal = agent._server_refusal
    reached = []

    def then_gone() -> str | None:
        got = refusal()  # the unit's server answers the check…
        # A create asks `_server_refusal` before it touches anything too; only `_ensure_server`'s own ask opens the
        # window this test is for.
        if got is None and sys._getframe(1).f_code.co_name == "_ensure_server":
            reached.append(True)
            agent.tmux.kill_server()  # …and is gone before `ensure_server(start=False)`
        return got

    monkeypatch.setattr(agent, "_server_refusal", then_gone)
    with pytest.raises(Exception):  # noqa: B017 — any refusal will do; what matters is the server below
        await _create("windowed", tmp_path)
    assert reached, "`_ensure_server`'s check did not pass, so the window was never reached"
    assert await asyncio.to_thread(agent.tmux.server_pid) is None, "the create started a server outside the unit"
    assert not [s for s in agent.sessions.values() if s.name == "windowed"]


# TD-2843: each test above sets the unit file on an agent already serving, so an agent that did not serve while the
# unit is down passed them all. This one starts the agent with the unit installed and no server.


async def test_an_agent_started_with_the_unit_installed_and_down_serves_and_refuses_a_create(tmp_path, monkeypatch):
    from conftest import FAST_TICK, wait_for

    from sessionorc import paths
    from sessionorc.agent import HostAgent

    monkeypatch.setenv("SHIFTLEAD_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("SHIFTLEAD_SESSION", raising=False)
    monkeypatch.setattr("sessionorc.agent_common.TICK_SECONDS", FAST_TICK)
    sock_name = private_socket_name()
    monkeypatch.setenv("SHIFTLEAD_TMUX_SOCKET", sock_name)
    tmux = Tmux(socket_name=sock_name)
    a = HostAgent(tmux=tmux)
    unit = tmp_path / "shiftlead-tmux.service"
    unit.write_text("[Service]\n")
    a.tmux_unit_file = unit  # before `serve`: the unit is installed and no server runs
    assert tmux.server_pid() is None

    async def no_push_child(secrets, mode, stdin=""):
        return [], "no push child in tests", False

    a._push_run = no_push_child
    task = asyncio.create_task(a.serve(paths.socket_path()))
    try:
        assert await wait_for(lambda: paths.socket_path().exists() and a._ticker is not None or task.done(), 5.0)
        assert not task.done(), f"the agent did not serve with the unit down: {task.exception()!r}"
        async with LocalClient() as person:
            assert await person.call("list") == [], "the agent does not answer a call"
        with pytest.raises(AgentError, match="shiftlead-tmux.service is installed and not running"):
            await _create("down", tmp_path)
        assert await asyncio.to_thread(tmux.server_pid) is None, "serving made a server outside the unit"
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        kill_private_server(tmux)


# TD-2848: a team's start is held only where a record it would replay here makes a pane (design §4.1, §6 *Schedule*).
# An unattended seat is written held, with none: a team whose only records here are seats starts under a refusal.


@pytest.mark.first_shape
async def test_a_team_whose_records_here_are_unattended_seats_alone_starts_under_a_refusal(agent, monkeypatch):
    import json

    import test_schedule as ts

    from sessionorc import paths

    seats = [ts._rec(f"{r}-ao", seat={"trigger": "asks"}, out_of_work=None, lane=[]) for r in ("techlead", "reader")]
    far = ts._rec("grinder-ao-1")  # a wound-down team needs a declared member: it runs on a linked node
    replays = await ts._setup(agent, monkeypatch, *seats, far)
    far.host = "far"
    (paths.launch_dir() / f"{agent._address(far)}.json").write_text(json.dumps({"name": far.id}), encoding="utf-8")
    agent._link_muxes["far"] = object()
    _refusing(agent, monkeypatch, [REFUSED])
    here = ts._rec("grinder-ao-2")
    here.host = agent.host
    assert await agent._team_refused([*seats, here]) == REFUSED, "a record here that makes a pane is refused"
    now = datetime.now(UTC)
    past = now - timedelta(minutes=2)
    ts._reading(agent, past + timedelta(days=7))
    agent._host_rec.setdefault("teams", {})["g"] = {
        "schedule_next": {"profile": "grind", "window": "week", "at": ts._iso(past)}
    }
    await agent._schedules(now)
    got = {c[0]: c[3].get("held") for c in replays.calls}
    assert got == {"techlead-ao": True, "reader-ao": True, "grinder-ao-1": False}, "a held seat held the start"
    assert ts._rec_of(agent)["schedule_fired"] == ts._iso(past)
