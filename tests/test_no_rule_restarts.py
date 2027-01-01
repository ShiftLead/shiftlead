"""TD-4750, design §6 *Keeping a team running*: rules 2 (a wanted restart), 6 (new work in a lane) and 7 (a brief
changed) are gone. A supervised member that is no built-in seat and not the director, carrying what each of them read,
is not closed, not started again and not sent to by the tick, before the switch-over's marker or after it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from conftest import park_ticks

from sessionorc import brief
from sessionorc.client import LocalClient

BOTH = [True, pytest.param(False, marks=pytest.mark.first_shape)]


@pytest.mark.integration
@pytest.mark.parametrize("switched", BOTH, ids=["after", "before"])
async def test_the_tick_leaves_a_member_carrying_what_the_removed_rules_read(agent, tmp_path, monkeypatch, switched):
    await park_ticks(agent)
    now = datetime.now(UTC)
    at = (now - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    source = tmp_path / "brief.md"
    source.write_text("the first brief\n")
    async with LocalClient() as person:
        params = {"dir": str(tmp_path), "adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"]}
        sid = (await person.call("create", name="w", unattended=True, supervised=True, lane=["free-pick"], **params))[
            "id"
        ]
        rec = agent.sessions[sid]
        rec.state, rec.confidence, rec.pending, rec.since = "idle", "hook", None, at
        rec.git = {"dirty": 0, "unpushed": 0}
        rec.restart_wanted = {"at": at, "why": "context bound"}
        rec.out_of_work = {"at": at, "why": "nothing pickable"}
        rec.repo = str(tmp_path)
        entry = {"id": "TD-001", "title": "x", "owner": "grinder", "kind": "build", "pickable": "yes"}
        agent._repos[str(tmp_path)] = {"name": "r", "root": str(tmp_path), "ledger": {"entries": [entry]}}
        rec.brief = brief.record({"base": str(source), "slots": {}})
        assert rec.brief
        source.write_text("the brief changed\n")
        closed, created, sent = AsyncMock(), AsyncMock(), AsyncMock()
        monkeypatch.setattr(agent, "_close", closed)
        monkeypatch.setattr(agent, "rpc_create", created)
        monkeypatch.setattr(agent, "_policy_send", sent)
        for tick in (now, now + timedelta(hours=1)):
            await agent._keep_running(tick)
        assert not closed.called and not created.called and not sent.called
        assert agent.sessions[sid] is rec and rec.restarts == [] and rec.inbox == []
        await person.call("kill", id=sid)
