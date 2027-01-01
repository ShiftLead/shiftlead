"""TD-4749's *Done when*: design §6 rules 8 and 9 are gone. No tick step or method reads whether a team wound down
or finished, no team start row is drawn, and §6 keeps the two numbers as *No rule*."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sessionorc import agent_steps, mail, work
from sessionorc.agent import HostAgent
from shiftlead.ui import inbox

ROOT = Path(__file__).resolve().parents[1]
READINGS = ("wound_down", "team_wound_down", "finished", "finished_alone", "gained")


@pytest.mark.unit
def test_no_tick_step_or_method_reads_whether_a_team_wound_down_or_finished():
    for name in READINGS:
        assert not hasattr(work, name), f"work.{name}"
    for name in ("_work_marks", "_work_replays", "_finished_pass", "_finished_closed_managers", "_wind_down_close"):
        assert not hasattr(HostAgent, name), name
    assert not hasattr(agent_steps, "FINISHED")
    for source in (ROOT / "src" / "sessionorc").glob("*.py"):
        assert not re.search(rf"\bwork(_mod)?\.({'|'.join(READINGS)})\b", source.read_text()), source.name


async def test_no_team_start_row(agent):
    """A mark an older build left on the home's record is read by nothing, and no press starts a team from one."""
    agent._host_rec.setdefault("teams", {})["g"] = {"work_waiting": {"at": "x", "members": {"a": ["TD-1"]}}}
    assert "work" not in await agent.rpc_host()
    assert not hasattr(inbox, "work_rows")
    assert not {"work_start", "clear_work"} & mail.PERSON_ONLY


@pytest.mark.unit
@pytest.mark.parametrize("rule", [8, 9])
def test_design_6_says_no_rule(rule):
    text = (ROOT / "docs" / "design" / "6-policies.md").read_text()
    assert re.search(rf"^ +{rule}\. \*\*No rule\.\*\*", text, re.M)
