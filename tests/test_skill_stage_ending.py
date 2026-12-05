"""TD-2668: `ao --skill` says how a stage's, an audit's or a job's session ends its run (design §4.9c *An outcome is
the session's word, checked*, §4.9e). A session that follows the skill alone ends its run without a refusal: it ends
with `ao stage end`, which the home takes and which releases its claim, and it says none of the `ao progress` endings
the skill tells it to leave out, one of which (`restart`) the home refuses from such a session."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from conftest import park_ticks

from sessionorc import agent_stage, paths
from sessionorc.agent_common import RpcError
from sessionorc.models import ProgressEntry, Session
from shiftlead.cli import skill_text

LANES = ["TD-700", "audit:g/docs", "board:1a2b3c4d", "pr:41"]


def _stage_bullet() -> str:
    text = skill_text()
    start = text.index("- **A stage's, an audit's or a job's session**")
    end = text.index("\n- ", start + 1)
    return text[start:end]


def test_the_skill_names_the_stage_end_and_the_endings_it_leaves_out():
    bullet = " ".join(_stage_bullet().split())
    assert '**`ao stage end <outcome> [--reason "…"]`** alone' in bullet
    assert "The home took its claim at the offer" in bullet
    assert "it says no `ao progress claim`, `done` or `none`, and no `ao progress restart`" in bullet
    assert "*a stage's session ends its stage*" in bullet, "the skill quotes the refusal it keeps the session from"


def test_the_skill_s_out_of_work_line_does_not_reach_a_stage_s_session():
    """The general `progress none … before you exit` line stands for a member; the stage bullet, right after it,
    is the one a stage's session reads, so the two never tell it opposite things unqualified."""
    text = skill_text()
    general = text.index('Out of work? `ao progress none --why "<the search>"` **before** you exit')
    assert text.index("- **A stage's, an audit's or a job's session**") > general


def _mark() -> None:
    paths.home().mkdir(parents=True, exist_ok=True)
    (paths.home() / "settings.yml").write_text("cut_over: 2026-12-01\n")


@pytest.mark.parametrize("lane", LANES)
async def test_a_session_following_the_skill_ends_its_run_without_a_refusal(agent, monkeypatch, lane):
    await park_ticks(agent)
    _mark()
    agent._read_cut_over()
    s = Session(
        id="ao-t-s", name="s", kind="interactive", adapter="shell", dir="/tmp/x", state="idle", team="g", lane=[lane]
    )  # fmt: skip
    # the home's offer took the claim (§4.9c act 5), so the skill tells the session to declare none
    s.progress = [ProgressEntry(ref=lane, status="claimed", source="declared")]
    s.host = agent.host
    agent.sessions[s.id] = s
    assert agent._holds_stage(s)
    monkeypatch.setattr(agent, "_is_self", lambda *_: True)
    monkeypatch.setattr(agent_stage.gatesweep, "origin_url", lambda _root: "git@github.com:o/r.git")
    body = SimpleNamespace(call=lambda **kw: {"entry": kw["tid"], "outcome": kw["outcome"], "went": "review"})
    monkeypatch.setattr(agent_stage, "stage_calls", lambda: body)

    command = re.search(r"`ao stage end <outcome>", _stage_bullet())
    assert command, "the skill names the command it ends with"
    got = await agent.rpc_stage_end(s.id, "work-pushed", caller=s.id)
    assert got["went"] == "review"
    assert not [e for e in s.progress if e.status == "claimed"], "the end released the claim"

    # what the skill tells it to leave out: the restart would have been refused
    with pytest.raises(RpcError, match="a stage's session ends its stage"):
        await agent.rpc_progress(s.id, status="restart", why="context bound", caller=s.id)
