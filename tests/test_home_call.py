"""A home call's module is found once (design §4.4 *What a build costs*, TD-4435): `agent_stage.home_call` searches the
installed packages at a name's first use alone, and keeps nothing it could not load."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from conftest import park_ticks
from test_homes import two  # noqa: F401 — the fixture
from test_stagerecord import repo  # noqa: F401 — the fixture `two` takes

from sessionorc import agent_stage
from sessionorc.agent_common import RpcError
from shiftlead import homes


@pytest.fixture
def searches(monkeypatch) -> list[str]:
    """The groups searched for, the real search kept."""
    asked: list[str] = []
    real = agent_stage.entry_points
    monkeypatch.setattr(agent_stage, "entry_points", lambda group: asked.append(group) or real(group=group))
    return asked


@pytest.mark.unit
def test_a_module_asked_for_twice_is_searched_for_once(searches):
    first = agent_stage.home_call("homes")
    assert first is homes and agent_stage.home_call("homes") is homes
    assert searches == [agent_stage.GROUP]


async def test_the_host_reading_of_three_repos_homes_searches_once_however_often_it_is_read(
    agent,
    two,  # noqa: F811
    searches,
):
    a, _b = two
    a.start("ao")
    await park_ticks(agent)
    branch = homes.read(a.store)
    agent._homes_read = {name: (branch, a.me.id) for name in ("one", "three", "two")}
    agent_stage._found.clear()  # what the agent's start asked for
    searches.clear()
    for _ in range(2):
        got = await agent.rpc_host()
        assert sorted(got["homes"]) == ["one", "three", "two"] and all(r["teams"] for r in got["homes"].values())
    assert searches == [agent_stage.GROUP]


@pytest.mark.unit
def test_a_name_the_group_lacks_and_a_module_that_will_not_load_are_refused_and_not_kept(monkeypatch):
    def broken():
        raise ImportError("no")

    module, group = object(), []
    monkeypatch.setattr(agent_stage, "entry_points", lambda **_kw: list(group))
    lacks = f"this install has no {agent_stage.GROUP} entry point homes: reinstall shiftlead, then try again"
    broke = "the homes code could not be loaded (ImportError): reinstall shiftlead"
    for entries, words in (([], lacks), ([SimpleNamespace(name="homes", load=broken)], broke)):
        group[:] = entries
        for _ in range(2):
            with pytest.raises(RpcError) as refused:
                agent_stage.home_call("homes")
            assert str(refused.value) == words
    group[:] = [SimpleNamespace(name="homes", load=lambda: module)]
    assert agent_stage.home_call("homes") is module
    group.clear()
    assert agent_stage.home_call("homes") is module, "kept from the first load that worked"
