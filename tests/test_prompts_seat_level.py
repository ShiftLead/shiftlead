"""TD-3083, design §4.9d *The prompts seat answers a permission prompt where the org has no director*: a repo's prompts
seat's fill closes on the *filled for* line alone, with neither the director's *at <level>* line nor its levels line;
and the host agent's `launch_slots` carries a launch record's `{org}`, the slot its rewrite compares."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from conftest import park_ticks

from sessionorc import reports
from sessionorc.agent_tick import filled_for
from sessionorc.client import LocalClient

pytestmark = pytest.mark.integration

SHELL = {"adapter": "agentshell", "argv": ["bash", "--norc", "--noprofile"], "unattended": True, "supervised": True}


@pytest.fixture(autouse=True)
def _no_gh(monkeypatch):
    monkeypatch.setattr(reports, "merged_prs", lambda *a, **kw: None)


async def _make(person, tmp_path, name: str, **kw) -> str:
    (tmp_path / name).mkdir(exist_ok=True)
    return (await person.call("create", **{**SHELL, "name": name, "dir": str(tmp_path / name), **kw}))["id"]


@pytest.mark.parametrize("builtin", ["prompts", None], ids=["prompts-seat", "director"])
async def test_a_prompts_seat_s_fill_carries_no_level_or_levels_line(agent, tmp_path, monkeypatch, builtin):
    await park_ticks(agent)
    async with LocalClient() as person:
        kw = {"builtin": builtin} if builtin else {}
        p = await _make(person, tmp_path, "prompts-r", prompt="brief", seat={"trigger": "prompt"}, **kw)
        rec = agent.sessions[p]
        rec.state, rec.exit_code = "exited", 0
        due = {"by": "prompt", "member": "ao-x-w", "prompt": "toolu_a", "at": "2026-12-10T00:00:00Z"}
        rec.seat_due = dict(due)
        closings: list[str | None] = []

        async def replay(s, why, *, closing=None, **_kw):
            closings.append(closing)

        async def login(*_a, **_kw):
            return {}

        async def refused(*_a, **_kw):
            return False

        monkeypatch.setattr(agent, "_replay", replay)
        monkeypatch.setattr(agent, "_builtin_login", login)
        monkeypatch.setattr(agent, "_start_refused", refused)
        await agent._fill(rec, datetime.now(UTC), [rec])
        [said] = closings
        assert said and said.startswith(filled_for(due)), said
        if builtin:
            assert said == filled_for(due), "the filled for line alone"
            assert "[shiftlead] at " not in said and "[shiftlead] levels:" not in said, said
        else:
            assert "[shiftlead] at " in said and "[shiftlead] levels:" in said, "the director's, for contrast"
        await person.call("kill", id=p)


async def test_launch_slots_carry_org_where_the_launch_record_has_it(agent, monkeypatch):
    org = {"text": "## Your repo\n\nthe paragraph"}
    made = {
        "a": {"prompt_from": {"slots": {"{org}": org}}},
        "b": {"prompt_from": {"slots": {"{repo}": {"text": "none"}, "{context}": {"text": "p.md"}}}},
    }
    monkeypatch.setattr(agent, "_read_launch", lambda address: made[address])
    assert agent._launch_slots("a") == {"{repo}": None, "{context}": None, "{org}": org}
    assert agent._launch_slots("b") == {"{repo}": {"text": "none"}, "{context}": {"text": "p.md"}}, "no {org}: none"
