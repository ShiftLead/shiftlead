"""TD-2668: `ao --skill` says how a stage's, an audit's or a job's session ends its run (design §4.9c *An outcome is
the session's word, checked*, §4.9e). A session that follows the skill alone ends its run without a refusal: it ends
with `ao stage end`, which the home takes and which releases its claim, and it says none of the `ao progress` endings
the skill tells it to leave out, one of which (`restart`) the home refuses from such a session. Working past half a day
it claims its own ref again, as the skill tells it, which the home takes and which renews the lease (§4.9c act 5)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import park_ticks

from sessionorc import agent_stage, paths
from sessionorc.agent_common import LEASE_TTL, RpcError
from sessionorc.models import ProgressEntry, Session
from shiftlead.cli import skill_text
from shiftlead.stage_read import _lapsed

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
    assert "it takes no first claim and says no `done`, `none`" in bullet
    assert "`ao progress restart`, which is refused" in bullet
    assert "Working past half a day, it claims its own ref again (`ao progress claim <ref>`)" in bullet
    assert "renews the lease, which lapses after 12h" in bullet
    assert LEASE_TTL.total_seconds() == 12 * 3600, "the skill's 12h is the lease's"
    assert "*a stage's session ends its stage*" in bullet, "the skill quotes the refusal it keeps the session from"


def test_the_skill_s_out_of_work_line_is_qualified_for_a_stage_s_session():
    """The general `progress none … before you exit` line stands for a member; the stage bullet says so in its own
    words, so a stage's session reading both is never told to say `none`."""
    assert "(the out-of-work line above is a member's)" in " ".join(_stage_bullet().split())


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

    # working past half a day it claims its own ref again (the skill's renewal): taken, and the lease is fresh
    old = (datetime.now(UTC) - timedelta(hours=11)).isoformat()
    s.progress[0].at = old
    await agent.rpc_progress(s.id, ref=lane, status="claimed", caller=s.id)
    claims = [e for e in s.progress if e.ref == lane and e.status == "claimed"]
    assert claims and all(e.at != old for e in claims), "the re-claim renewed the lease"
    assert not _lapsed(s, lane, datetime.now(UTC) + timedelta(hours=2)), "past the old claim's 12h, still held"
    assert agent._holds_stage(s)

    command = re.search(r"`ao stage end <outcome>", _stage_bullet())
    assert command, "the skill names the command it ends with"
    got = await agent.rpc_stage_end(s.id, "work-pushed", caller=s.id)
    assert got["went"] == "review"
    assert not [e for e in s.progress if e.status == "claimed"], "the end released the claim"

    # what the skill tells it to leave out: the restart would have been refused
    with pytest.raises(RpcError, match="a stage's session ends its stage"):
        await agent.rpc_progress(s.id, status="restart", why="context bound", caller=s.id)
