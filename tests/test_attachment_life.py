"""An attachment's life (design §4.4 *An attachment's life*, §4.6 *Run-log retention*, TD-469): a
session's `attachments/<session>/` goes by the run-log sweep's bound once no record of the session is
live, its folder removed once empty; a live session's is kept whole; `runs_keep_days: 0` turns off the
age rule alone, `runs_keep_mb` still bounding."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from conftest import park_ticks

from sessionorc import paths
from sessionorc.client import LocalClient


def _files(tmp_path, ages: dict[str, int]):
    """`attachments/<session>/<file>` for each `"<session>/<file>": age in days`."""
    now = datetime.now(UTC)
    out = {}
    for rel, days in ages.items():
        f = paths.attachments_dir() / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
        t = (now - timedelta(days=days)).timestamp()
        os.utime(f, (t, t))
        out[rel] = f
    return out


@pytest.mark.integration
async def test_the_sweep_takes_an_ended_sessions_old_attachments_and_keeps_a_live_ones(agent, tmp_path):
    # TD-1087: the fixture's loop sweeps too, and under load its sweep took `ao-gone-1/old.png` while
    # the test's own was reading it (`FileNotFoundError`): the test owns the sweep
    await park_ticks(agent)
    (paths.home() / "hosts.yml").write_text("local:\n  runs_keep_days: 7\n")
    f = _files(
        tmp_path,
        {"ao-gone-1/old.png": 8, "ao-ended-2/old.png": 8, "ao-ended-2/young.png": 1, "ao-live-3/old.png": 30},
    )
    await asyncio.to_thread(agent._prune_runs, datetime.now(UTC), set(), {"ao-live-3"})
    assert not f["ao-gone-1/old.png"].exists() and not f["ao-gone-1/old.png"].parent.exists()  # folder too
    assert not f["ao-ended-2/old.png"].exists() and f["ao-ended-2/young.png"].exists()  # a young file stays
    assert f["ao-live-3/old.png"].exists()  # a live session's, whatever its age
    await asyncio.to_thread(agent._prune_runs, datetime.now(UTC), set())  # no live reading: nothing swept
    assert f["ao-ended-2/young.png"].exists()


@pytest.mark.integration
async def test_a_session_created_after_the_sweeps_reading_keeps_its_old_attachments(agent, tmp_path):
    """TD-2124: the pass reads the records again just before an age removal, for a session's folder and for a draft
    it claimed, so a stale reading loses neither; an ended session's files still go on that same reading."""
    await park_ticks(agent)
    (paths.home() / "hosts.yml").write_text("local:\n  runs_keep_days: 7\n")
    reading: set[str] = set()  # the sweep's reading, taken before the create
    async with LocalClient() as person:
        sid = (
            await person.call(
                "create", name="m", dir=str(tmp_path), adapter="shell", argv=["bash", "--norc"], unattended=True
            )
        )["id"]
    f = _files(
        tmp_path,
        {
            f"{sid}/old.png": 30,
            "ao-gone-1/old.png": 30,
            "draft-0000000a/old.png": 30,
            "draft-0000000b/old.png": 30,
        },
    )
    at = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    for token, by in (("draft-0000000a", sid), ("draft-0000000b", "ao-gone-1")):
        (paths.attachments_dir() / token / paths.DRAFT_CLAIM).write_text(json.dumps({"by": by, "at": at}))
    await asyncio.to_thread(agent._prune_runs, datetime.now(UTC), set(), reading)
    assert f[f"{sid}/old.png"].exists() and f["draft-0000000a/old.png"].exists()
    assert not f["ao-gone-1/old.png"].exists() and not f["draft-0000000b/old.png"].exists()


@pytest.mark.integration
async def test_runs_keep_days_0_deletes_no_attachment_by_age(agent, tmp_path):
    """A zero keep time turns off the age rule alone: this file is far under `runs_keep_mb`, which
    `tests/test_disk_sweep.py` holds still bounds an ended session's attachments (TD-2754)."""
    await park_ticks(agent)  # TD-1087: as above
    (paths.home() / "hosts.yml").write_text("local:\n  runs_keep_days: 0\n")
    f = _files(tmp_path, {"ao-gone-4/old.png": 400})
    await asyncio.to_thread(agent._prune_runs, datetime.now(UTC), set(), set())
    assert f["ao-gone-4/old.png"].exists()


@pytest.mark.integration
async def test_the_tick_reads_a_record_as_live_until_it_ends(agent, tmp_path):
    """The tick passes the ids of records neither exited nor closed: an exited session's old file
    goes on the sweep, a running one's stays."""
    from sessionorc.models import Session

    # TD-768: the fixture's loop could take the sweep this test resets `_pruned_at` for, and the
    # test's tick then skipped it and returned while the loop's sweep still ran in its thread
    await park_ticks(agent)
    (paths.home() / "hosts.yml").write_text("local:\n  runs_keep_days: 7\n")
    run = Session(id="ao-run-5", name="r", kind="interactive", adapter="shell", dir=str(tmp_path))
    ended = Session(id="ao-end-6", name="e", kind="interactive", adapter="shell", dir=str(tmp_path))
    ended.set_state("exited", confidence="scraped")
    agent.sessions[run.id] = run
    agent.sessions[ended.id] = ended
    f = _files(tmp_path, {"ao-run-5/old.png": 8, "ao-end-6/old.png": 8})
    seen = []
    real = agent._prune_runs
    agent._prune_runs = lambda now, live, live_ids=None, scratch=None, named=None: (
        seen.append(live_ids),
        real(now, live, live_ids, scratch),
    )
    agent._pruned_at = datetime.min.replace(tzinfo=UTC)
    await agent.tick()
    await agent._prune_task  # a detached pass the tick never waits on (§4.6 *The disk sweep*, TD-1945)
    assert seen and "ao-run-5" in seen[-1] and "ao-end-6" not in seen[-1]
    assert f["ao-run-5/old.png"].exists() and not f["ao-end-6/old.png"].exists()
