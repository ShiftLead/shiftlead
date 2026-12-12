"""TD-2734, design §4.2b *A launch's pick reads the logins*: before a pick that launches, the host agent reads the
logins again by one poll pass (`tools.repoll`) where the kept read is older than `LOGINS_FRESH`, so an expired
sign-in is not picked and a login signed in outside a tools shell is. Two picks at once make one pass; a failed pass
leaves the kept read, which the pick takes; the read-only callers take the kept read. The suite's host agents make no
read at start (`tools.READ_AT_START`), so each test seeds a kept read and ages it by its kept time; `tools.repoll` is
stood in for by a pass that reads each login's sign-in from the test's own table, as the real one reads it from the
login's folder."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import park_ticks
from test_login_move import LOGINS, ORDER, _stage_session

from sessionorc import adapters, paths, tools
from sessionorc.adapters import LaunchSpec
from sessionorc.agent import LOGINS_FRESH
from sessionorc.agent_common import RpcError

pytestmark = pytest.mark.integration

LIST = ["hookstub:first", "hookstub:second"]


def _read(states: dict[str, str]) -> dict:
    """A `tools` read of one hookstub card: each login on an account of its own that offers opus, in `states`' state."""
    names = [lk.split(":")[1] for lk in ORDER]
    return {
        "tools": [
            {
                "adapter": "hookstub",
                "accounts": [{"key": f"acct-{n}", "models": {"families": ["opus"]}} for n in names],
                "logins": [
                    {"name": n, "state": states.get(f"hookstub:{n}", "signed_in"), "account": f"acct-{n}"}
                    for n in names
                ],
            }
        ]
    }


@pytest.fixture
def launched(hookstub, monkeypatch):
    """The stub adapter's launch, recording the profile each was handed."""
    seen: list[dict] = []

    def launch(*, profile, resume, prompt, unattended, cwd, name="", **kw):
        seen.append({"profile": profile, **kw})
        return LaunchSpec(argv=["bash", "--norc"])

    monkeypatch.setattr(hookstub, "launch", launch)
    return seen


@pytest.fixture
def logins(agent, monkeypatch):
    """Each login's sign-in as the tool's files would read it now (`states`), a kept read of it as it stood, and the
    pass that reads it again (`passes` counts them; `fail` makes the next fail; `hold` keeps a pass in flight)."""
    st = SimpleNamespace(states={}, passes=0, fail=False, hold=None)

    def repoll(kept, salt, home=None, memory=None, emptied=None):
        st.passes += 1
        if st.hold is not None:
            st.hold.wait(5)
        if st.fail:
            raise OSError("the login's folder could not be read")
        return _read(st.states)

    monkeypatch.setattr(tools, "repoll", repoll)
    monkeypatch.setattr(agent, "rpc_gate", AsyncMock(return_value={"accounts": {}}))
    agent._usage, agent._usage_acct = {}, {}
    (paths.home() / "logins.yml").write_text(LOGINS)
    agent._tools_kept, agent._tools_fresh_at = _read({}), time.monotonic()
    return st


def _age(agent, by: float = LOGINS_FRESH + 1) -> None:
    agent._tools_fresh_at = time.monotonic() - by


async def test_an_expired_sign_in_is_passed_over_past_logins_fresh_and_the_kept_read_stands_within_it(agent, logins):
    await park_ticks(agent)
    logins.states["hookstub:first"] = "not_signed_in"  # the login's folder no longer signs it in
    assert await agent._pick_here(LIST, "opus") == "hookstub:first", "within LOGINS_FRESH the kept read stands"
    assert logins.passes == 0
    _age(agent)
    assert await agent._pick_here(LIST, "opus") == "hookstub:second", "the expired sign-in is not picked"
    assert logins.passes == 1
    assert await agent._pick_here(LIST, "opus") == "hookstub:second" and logins.passes == 1, "the pass was kept"


async def test_a_login_signed_in_outside_a_tools_shell_is_picked_by_the_next_launch_past_logins_fresh(agent, logins):
    await park_ticks(agent)
    agent._tools_kept = _read({"hookstub:first": "not_signed_in"})
    assert await agent._pick_here(LIST, "opus") == "hookstub:second"
    logins.states.clear()  # signed in inside its container: no tools shell polled it
    _age(agent)
    assert await agent._pick_here(LIST, "opus") == "hookstub:first"


async def test_two_picks_at_once_make_one_pass(agent, logins):
    await park_ticks(agent)
    _age(agent)
    logins.hold = threading.Event()
    first = asyncio.create_task(agent._pick_here(LIST, "opus"))
    second = asyncio.create_task(agent._pick_here(LIST, "opus"))
    await asyncio.sleep(0.2)
    logins.hold.set()
    assert await asyncio.gather(first, second) == ["hookstub:first", "hookstub:first"]
    assert logins.passes == 1, "the second waited on the first's pass and took it"


async def test_a_failed_pass_leaves_the_kept_read_which_the_pick_takes_and_counts_as_a_pass(agent, logins, caplog):
    await park_ticks(agent)
    _age(agent)
    logins.fail = True
    logins.states["hookstub:first"] = "not_signed_in"
    assert await agent._pick_here(LIST, "opus") == "hookstub:first", "the kept read, as it stood"
    assert logins.passes == 1 and agent._tools_fresh_failing
    await agent._pick_here(LIST, "opus")
    assert logins.passes == 1, "a failing pass is tried at most once a LOGINS_FRESH"
    _age(agent)
    await agent._pick_here(LIST, "opus")
    assert logins.passes == 2
    said = [r for r in caplog.records if "a launch's read of the logins failed" in r.getMessage()]
    assert len(said) == 1, "logged once until one succeeds"
    logins.fail = False
    _age(agent)
    assert await agent._pick_here(LIST, "opus") == "hookstub:second" and not agent._tools_fresh_failing


async def test_a_pass_a_logins_write_overtook_is_not_kept_and_sets_no_time(agent, logins, monkeypatch):
    await park_ticks(agent)
    _age(agent)
    at = agent._tools_fresh_at
    logins.hold = threading.Event()
    pick = asyncio.create_task(agent._pick_here(LIST, "opus"))
    await asyncio.sleep(0.2)
    agent._tools_gen += 1  # what a logins write does (`agent_logins`)
    agent._tools_kept = None
    logins.hold.set()
    await pick
    assert agent._tools_kept is None and agent._tools_fresh_at == at, "the next pick reads in full"
    full = AsyncMock(side_effect=RpcError("this host's tools could not be read: OSError"))
    monkeypatch.setattr(agent, "_tools_read_held", full)
    with pytest.raises(RpcError, match="could not be read"):
        await agent._pick_here(LIST, "opus")
    with pytest.raises(RpcError):
        await agent._pick_here(LIST, "opus")
    assert full.await_count == 2 and agent._tools_fresh_at == at, "a failing full read sets no time: tried each ask"


async def test_team_show_and_builtins_show_make_the_pass_only_with_fresh(agent, logins, monkeypatch):
    await park_ticks(agent)
    body = SimpleNamespace(
        call=lambda **kw: {"rows": kw["rows"]}, builtins_view=lambda **kw: {"rows": kw["rows"], "nodes": []}
    )
    monkeypatch.setattr("sessionorc.agent_settings.home_call", lambda name: body)
    monkeypatch.setattr(agent, "_team_head", lambda *_a: {})
    logins.states["hookstub:first"] = "not_signed_in"
    _age(agent)
    for verb in (agent.rpc_team_show, agent.rpc_builtins_show):
        got = await verb()
        assert got["rows"]["hookstub:first"]["state"] == "signed_in" and logins.passes == 0, "without fresh: kept"
    got = await agent.rpc_team_show(fresh=True)
    assert got["rows"]["hookstub:first"]["state"] == "not_signed_in" and logins.passes == 1
    _age(agent)
    got = await agent.rpc_builtins_show(fresh=True)
    assert got["rows"]["hookstub:first"]["state"] == "not_signed_in" and logins.passes == 2


async def test_a_running_session_whose_sign_in_expires_moves_down_the_list_once_logins_fresh_has_passed(
    agent, tmp_path, launched, logins, monkeypatch
):
    monkeypatch.setattr(adapters, "handoff_of", lambda ad, path: "")
    sid = await _stage_session(agent, tmp_path)
    agent._tools_kept, agent._tools_fresh_at = _read({}), time.monotonic()
    logins.states["hookstub:first"] = "not_signed_in"
    await agent._login_moves(datetime.now(UTC))
    assert agent.sessions[sid].login == "hookstub:first" and logins.passes == 0, "the kept read still signs it in"
    _age(agent)
    await agent._login_moves(datetime.now(UTC))
    assert logins.passes == 1 and agent.sessions[sid].login == "hookstub:second", "moved, with no Check again"
    assert launched[-1]["profile"] == "second"


async def test_a_tick_with_no_movable_session_makes_no_pass_from_the_move_pass(agent, logins):
    await park_ticks(agent)
    _age(agent)
    await agent._login_moves(datetime.now(UTC))
    assert logins.passes == 0
