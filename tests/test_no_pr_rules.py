"""TD-4751, design §6 *Keeping a team running*: rules 10 (the cadence check), 11 (merged without its read) and 12
(conventions relayed) are gone. The tick reads nothing for them, a record holds none of their fields, the Inbox draws
no row from one stored before, and no row of theirs is snoozed or dismissed. The stage merge's and the sync merge's
gate stand in their own tests (`test_stage_merge.py`, `test_sync_pass.py`)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from conftest import park_ticks

from sessionorc import cadence, held
from sessionorc.client import AgentError, LocalClient
from sessionorc.models import ProgressEntry, Session
from shiftlead.ui import inbox

BOTH = [True, pytest.param(False, marks=pytest.mark.first_shape)]  # after the switch-over's marker, and before it
# a record as the removed rules left it: a second fail, two crossings not dismissed, a reading of the conventions
STORED = {
    "checks": [{"pr": 7, "at": "2026-12-01T00:00:00Z", "verdict": "fail", "failed": ["review"], "row": "x"}],
    "held_missed": [{"pr": n, "at": "2026-12-01T00:00:00Z", "paths": ["a"]} for n in (7, 8)],
    "conventions_seen": {"at": "2026-12-01T00:00:00Z", "headings": []},
}


def _record() -> Session:
    return Session(
        id="ao-t-w", name="w", kind="interactive", adapter="shell", dir="/tmp/x", state="idle", team="g",
        supervised=True, unattended=True, review={"reader": "techlead", "held": ["**"]},
    )  # fmt: skip


def test_a_record_stored_with_the_removed_fields_loads_and_draws_no_row():
    old = {**_record().to_dict(), **STORED}
    loaded = Session.from_dict(old).to_dict()
    assert not set(STORED) & set(loaded)
    assert not [r for r in inbox.state_rows([old]) if r.get("sid") == "ao-t-w"]


@pytest.mark.parametrize("switched", BOTH, ids=["after", "before"])
async def test_the_tick_reads_no_merged_or_done_pr_of_a_member(agent, monkeypatch, switched):
    await park_ticks(agent)
    rec = _record()
    rec.repo = "/tmp/x"
    rec.progress = [ProgressEntry(ref="TD-1", status="done", pr=7)]
    agent.sessions[rec.id] = rec
    agent._repos["/tmp/x"] = {"name": "x", "root": "/tmp/x"}
    sent = AsyncMock()
    monkeypatch.setattr(agent, "_policy_send", sent)
    asked: list[object] = []
    monkeypatch.setattr(cadence, "gate", lambda *a: asked.append(a))
    monkeypatch.setattr(cadence, "check", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(cadence, "head", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(held, "paged_files", lambda *a, **k: asked.append(a) or [])
    earlier = asyncio.all_tasks()
    # a day on: the parked loop's own tick has just read, and a pass every five minutes would not be due
    await agent._keep_running(datetime.now(UTC) + timedelta(days=1))
    # a pass the tick starts is a task of its own: run them all out, or nothing it would ask has been asked yet
    if started := asyncio.all_tasks() - earlier:
        _, running = await asyncio.wait(started, timeout=10)
        assert not running, running
    assert not asked and not sent.called and agent.person_inbox == []


@pytest.mark.parametrize("kind", ["cadence:7", "held"])
async def test_no_row_of_theirs_is_snoozed_or_dismissed(agent, kind):
    async with LocalClient() as person:
        with pytest.raises(AgentError, match="unknown row kind"):
            await person.call("attention_snooze", id="ao-t-w", kind=kind, until="2027-02-01T00:00:00Z")
        with pytest.raises(AgentError, match="unknown method"):
            await person.call("clear_mark", id="ao-t-w", kind="held")
