"""TD-4750, design §6 *Keeping a team running*: rules 2 (a wanted restart), 6 (new work in a lane) and 7 (a brief
changed) are gone. A supervised member that is no built-in seat and not the director, in the state each of them acted on
(rule 7 twice: a changed brief and a person's Apply), is not closed, not started again and not sent to by the tick,
before the switch-over's marker or after it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import park_ticks

from sessionorc.client import LocalClient

BRIEFS = Path(__file__).resolve().parents[1] / "src" / "shiftlead" / "briefs"
BOTH = [True, pytest.param(False, marks=pytest.mark.first_shape)]


# each rule's member, in the state the removed code acted on; a name per rule, so a failure says which came back
ACTS_ON = {
    "wanted-restart": lambda at: {"restart_wanted": {"at": at, "why": "context bound"}},
    "new-in-lane": lambda at: {
        "out_of_work": {"at": at, "why": "nothing pickable"},
        "lane_seen": {"at": at, "ids": []},
    },
    "brief-changed": lambda at: {"brief_changed": {"at": at, "paths": ["brief.md"]}},
    "flow-applied": lambda at: {"relaunch": {"at": at}},
}


@pytest.mark.integration
@pytest.mark.parametrize("switched", BOTH, ids=["after", "before"])
@pytest.mark.parametrize("rule", ACTS_ON)
async def test_the_tick_leaves_a_member_a_removed_rule_acted_on(agent, tmp_path, monkeypatch, rule, switched):
    await park_ticks(agent)
    now = datetime.now(UTC)
    at = (now - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    async with LocalClient() as person:
        params = {"dir": str(tmp_path), "adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"]}
        sid = (await person.call("create", name="w", unattended=True, supervised=True, lane=["free-pick"], **params))[
            "id"
        ]
        rec = agent.sessions[sid]
        rec.state, rec.confidence, rec.pending, rec.since = "idle", "hook", None, at
        rec.git = {"dirty": 0, "unpushed": 0}
        rec.repo = str(tmp_path)
        entry = {"id": "TD-001", "title": "x", "owner": "grinder", "kind": "build", "pickable": "yes"}
        agent._repos[str(tmp_path)] = {"name": "r", "root": str(tmp_path), "ledger": {"entries": [entry]}}
        for field, value in ACTS_ON[rule](at).items():
            setattr(rec, field, value)  # `lane_seen` and `brief_changed` are no fields now: an old record's
        closed, created, sent = AsyncMock(), AsyncMock(), AsyncMock()
        monkeypatch.setattr(agent, "_close", closed)
        monkeypatch.setattr(agent, "rpc_create", created)
        monkeypatch.setattr(agent, "_policy_send", sent)
        for tick in (now, now + timedelta(hours=1)):
            await agent._keep_running(tick)
        assert not closed.called and not created.called and not sent.called
        assert agent.sessions[sid] is rec and rec.restarts == [] and rec.inbox == []
        await person.call("kill", id=sid)


@pytest.mark.parametrize("brief", sorted(BRIEFS.glob("*.md")) + [BRIEFS.parent / "skill.md"], ids=lambda p: p.name)
def test_no_shipped_brief_promises_a_removed_rule(brief):
    text = " ".join(brief.read_text().split()).lower()
    for gone in (
        "host agent starts you again",
        "closes you and starts you again",
        "your brief changed",
        "follows you",
        "lane gained an entry",
    ):
        assert gone not in text, f"{brief.name} still promises: {gone!r}"
