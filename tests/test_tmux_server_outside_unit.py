"""TD-2514: where the home's tmux unit is installed, the host agent starts no tmux server outside it (design §4.1).

On 2026-11-29 a server outside the unit held the default socket: `shiftlead-tmux.service` restarted ~48 times in
two minutes, and the sessions ran outside its memory limit. `ensure_server` ran `start-server`, so it could make
such a server itself. These tests run the agent on a private socket with the unit file pointed at a temp path.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from sessionorc import identity
from sessionorc.client import AgentError, LocalClient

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
