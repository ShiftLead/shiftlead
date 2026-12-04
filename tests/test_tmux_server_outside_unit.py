"""TD-2514: where the home's tmux unit is installed, the host agent starts no tmux server outside it (design §4.1).

On 2026-11-29 a server outside the unit held the default socket: `shiftlead-tmux.service` restarted ~48 times in
two minutes, and the sessions ran outside its memory limit. `ensure_server` ran `start-server`, so it could make
such a server itself. These tests run the agent on a private socket with the unit file pointed at a temp path.
"""

from __future__ import annotations

import asyncio

import pytest

from sessionorc import identity
from sessionorc.client import LocalClient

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
